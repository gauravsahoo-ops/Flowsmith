"""The workflow execution engine (spec 8).

execute_workflow() runs a validated workflow in topological order,
passing items between nodes along typed edges, honoring branches,
errors, skips, timeouts and cancellation.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import inspect
import json
import logging
import os
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Awaitable, Callable

import httpx

from app.connectors import ConnectorError
from app.connectors import get_registry as get_connector_registry
from app.credentials.service import CredentialError
from app.engine import expressions
from app.engine.errors import (
    NodeCancelledError,
    NodeExecutionError,
    NodeTimeoutError,
)
from app.engine.graph import build_graph, topological_sort, validate_graph
from app.engine.node_base import NodeContext, NodeResult
from app.nodes.registry import NODE_REGISTRY
from app.orchestration.retry import (
    MAX_RETRY_BACKOFF_S,
    retry_budget,
    retry_delay,
)
from app.orchestration.scheduler import (
    DEFAULT_MAX_PARALLELISM,
    _merge_mode,
    schedule_graph,
)
from app.schemas.workflow import Workflow, WorkflowNode

logger = logging.getLogger("engine")

NodeResults = dict[str, dict[str, list[dict[str, Any]]]]

# Per-record trace rows are the execution-log contract: each processed item
# gets its own row (inputs/outputs/status/searchable note). The upper bound
# only protects a single node from writing an unbounded trace/telemetry
# payload for pathological batches; the remainder is reported explicitly in
# one summary row instead of silently disappearing. Override with
# FLOWSMITH_MAX_ITEM_TRACE_STEPS.
try:
    MAX_INDIVIDUAL_TRACE_ITEMS = max(
        1, int(os.environ.get("FLOWSMITH_MAX_ITEM_TRACE_STEPS", "2500") or "2500")
    )
except (TypeError, ValueError):
    MAX_INDIVIDUAL_TRACE_ITEMS = 2500


def _retry_delay(backoff: float, retries: int, retry_after: Any = None) -> float:
    """Return a bounded, safe retry delay (thin wrapper over the policy module).

    Reads ``MAX_RETRY_BACKOFF_S`` from this module at call time so tests that
    patch ``app.engine.executor.MAX_RETRY_BACKOFF_S`` still clamp the result.
    """
    return retry_delay(backoff, retries, retry_after, max_delay=MAX_RETRY_BACKOFF_S)


MERGE_MODES = ("wait_for_all", "wait_for_one", "combine")


@dataclass
class ExecutionResult:
    """Outcome of one workflow run (spec 25, 51.1)."""

    status: str = "success"
    results: NodeResults = field(default_factory=dict)
    skipped: list[str] = field(default_factory=list)
    node_errors: dict[str, NodeExecutionError] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    # Live step stream sink. Kept off the persisted record; execute_workflow
    # points it at the context emitter so _add_step can publish node.step.
    emit_event: Callable[..., Any] | None = field(default=None, repr=False)
    inputs: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    error: NodeExecutionError | None = None
    # Durable pause: a node asked the engine to stop before scheduling its
    # children (human approval, mid-loop agent tool approval, etc.). The
    # execution row owns the pause state; these fields let the runtime persist
    # or recover it even if the node could not write the row itself.
    paused: bool = False
    paused_node_id: str | None = None
    pause_info: dict[str, Any] | None = None
    # perf_counter has sub-millisecond resolution on Windows; monotonic can
    # return the same tick for very fast workflows, producing a misleading
    # 0.0ms duration. Only differences are used, so the epoch is arbitrary.
    started_at: float = field(default_factory=time.perf_counter)
    finished_at: float | None = None
    # Phase 14: PASS/FAIL/DIFF report when this run was a workflow test.
    test_report: dict[str, Any] | None = None

    @property
    def duration_ms(self) -> float:
        end = self.finished_at or time.monotonic()
        return (end - self.started_at) * 1000


def _cap(value: Any, depth: int = 25, max_items: int = 500, max_str: int = 500) -> Any:
    """Bound trace payloads so huge node I/O can't bloat the row (spec 26).

    Preserves all primitive values (int, float, bool, None, normal strings)
    and allows deep nesting (depth=25) so API output structures are never
    corrupted into "[truncated] (str)" or "[truncated] (int)".
    """
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    if isinstance(value, str):
        return value[:max_str] + "…" if len(value) > max_str else value
    if depth <= 0:
        return f"[truncated] ({type(value).__name__})"
    if isinstance(value, list):
        out = [_cap(v, depth - 1, max_items, max_str) for v in value[:max_items]]
        if len(value) > max_items:
            out.append(f"[{len(value) - max_items} more items truncated]")
        return out
    if isinstance(value, dict):
        out = {k: _cap(v, depth - 1, max_items, max_str) for k, v in list(value.items())[:max_items]}
        if len(value) > max_items:
            out["[truncated]"] = f"{len(value) - max_items} more keys"
        return out
    return value


def _add_step(
    result: ExecutionResult,
    *,
    node_id: str,
    node_type: str,
    status: str,
    started_at: str,
    duration_ms: float,
    inputs: list[dict[str, Any]] | None = None,
    outputs: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
    note: str | None = None,
    attempts: int = 1,
    retries: int = 0,
    trace_id: str | None = None,
    span_id: str | None = None,
    memory_delta_kb: float | None = None,
    item_index: int | None = None,
    item_total: int | None = None,
) -> None:
    # Phase 13 (workflow debugger) & Roadmap C (Distributed Tracing):
    # attempts/retries and W3C trace identifiers for execution waterfall
    from app.telemetry.tracer import get_current_span_id, get_current_trace_id

    current_trace = trace_id or get_current_trace_id()
    current_span = span_id or get_current_span_id()

    step_data: dict[str, Any] = {
        "node_id": node_id,
        "node_type": node_type,
        "status": status,
        "started_at": started_at,
        "duration_ms": round(duration_ms, 1),
        # Callers pass already-_cap()'d payloads; re-capping here was a
        # redundant full tree copy on every per-item trace row.
        "inputs": inputs,
        "outputs": outputs,
        "error": error,
        "note": note,
        "attempts": max(1, attempts),
        "retries": max(0, retries),
    }
    if current_trace:
        step_data["trace_id"] = current_trace
    if current_span:
        step_data["span_id"] = current_span
    if memory_delta_kb is not None:
        step_data["memory_delta_kb"] = memory_delta_kb
    if item_index is not None:
        step_data["item_index"] = item_index
    if item_total is not None:
        step_data["item_total"] = item_total
    # Stable per-run identifier lets the live UI dedupe a step that is later
    # replaced by the authoritative trace fetch at terminal.
    step_data["step_id"] = f"stp_{len(result.trace) + 1}_{node_id}"

    result.trace.append(step_data)
    emit_event = getattr(result, "emit_event", None)
    # Skipped descendants are bookkeeping, not executed steps; publishing
    # them would also change the persisted node_statuses contract.
    if emit_event is not None and status != "skipped":
        try:
            # Live UI events must stay small: a loop/API node can emit
            # thousands of records, and shipping them to the browser blocks
            # the editor while it renders. The persisted trace keeps the
            # larger bounded window; interactive views show 10 + a marker.
            from app.engine.redact import preview_sanitize

            emit_event(
                "node.step",
                node_id=node_id,
                status=status,
                step=preview_sanitize(step_data, max_items=10),
            )
        except Exception:  # live telemetry must never fail the run
            logger.exception("failed to emit live step event for %s", node_id)


def _setting_float(settings: dict[str, Any], key: str) -> float | None:
    """Parse a positive float setting; None when absent/invalid."""
    try:
        value = float(settings.get(key) or 0)
    except (TypeError, ValueError):
        return None
    return value if value > 0 else None


async def execute_workflow(
    workflow: Workflow,
    trigger_items: list[dict[str, Any]] | None = None,
    *,
    execution_id: str = "exec_test",
    http_client: httpx.AsyncClient | None = None,
    cancel_event: asyncio.Event | None = None,
    event_sink: Callable[[dict[str, Any]], None] | None = None,
    credential_resolver: Callable[[dict[str, str]], dict[str, Any]] | None = None,
    env_vars: dict[str, str] | None = None,
    initial_results: NodeResults | None = None,
    storage_seed: dict[str, Any] | None = None,
    execution_depth: int = 0,
    workspace_id: str | None = None,
    user_id: int | None = None,
    approval_owner: dict[str, Any] | None = None,
    on_node_output: Callable[[str, Any], Awaitable[None] | None] | None = None,
    single_item: bool = False,
) -> ExecutionResult:
    """Run the workflow and return per-node results (spec 8.5).

    `cancel_event` lets an external caller (e.g. the API) cancel a
    running execution; the engine stops between nodes and marks the
    execution cancelled.

    `event_sink` receives every event *as it happens* (live streaming
    for spec 10), in addition to the collected `result.events`.

    `credential_resolver` decrypts a node's `credentials` map
    (`{type: id}` -> `{type: decrypted_data}`) right before the node
    runs (spec 29.5); without it nodes get an empty credentials dict.

    `env_vars` are workspace environment variables resolved by the
    runtime (Phase 31) and exposed to expressions as `{{ $env.KEY }}`.

    `initial_results` replays persisted outputs of already-completed
    nodes (durable pause/resume, Phase 32): those nodes are not
    re-executed, so resuming an approval never re-runs upstream side
    effects.     `storage_seed` pre-loads the per-run KV store (e.g. the
    recorded approval decision).

    `execution_depth` tracks sub-workflow nesting (Phase 8): nodes that
    spawn child executions increment it so the recursion guard in the
    sub_workflow node can bound nesting.

    Workflow settings honored (spec 8.2/8.3):
    - `timeout_seconds`: kill the whole run and mark it 'timeout'.
    - `max_parallelism`: how many independent branches run at once.
    """
    skip_params = set(initial_results.keys()) if initial_results else None
    validate_graph(workflow, skip_param_nodes=skip_params)
    graph = build_graph(workflow)
    order = topological_sort(graph)
    node_name_map = expressions.build_node_name_map(graph)
    trigger_items = trigger_items if trigger_items is not None else [{}]

    workflow_timeout = _setting_float(workflow.settings, "timeout_seconds")
    try:
        max_parallelism = int(workflow.settings.get("max_parallelism", DEFAULT_MAX_PARALLELISM) or DEFAULT_MAX_PARALLELISM)
    except (TypeError, ValueError):
        max_parallelism = DEFAULT_MAX_PARALLELISM
    max_parallelism = max(1, min(32, max_parallelism))

    result = ExecutionResult()
    event_queue: list[dict[str, Any]] = []
    cancelled = cancel_event or asyncio.Event()

    def _forward(ev: dict[str, Any]) -> None:
        event_queue.append(ev)
        if event_sink is not None:
            event_sink(ev)

    if http_client is None:
        from app.utils.async_http import get_shared_async_client
        http_client = get_shared_async_client(timeout=httpx.Timeout(30.0))
    ctx = NodeContext(
        execution_id=execution_id,
        workflow_id=workflow.id,
        logger=logger,
        http_client=http_client,
        emit_event=_forward,
        env_vars=env_vars,
        execution_depth=execution_depth,
        cancel_event=cancelled,
        workspace_id=workspace_id,
        user_id=user_id,
        approval_owner=approval_owner,
    )
    # $('Node Name') alias map is immutable for the run; build once instead
    # of rebuilding per node (and per loop iteration).
    ctx._node_name_map = node_name_map
    # Publish each trace step as it is recorded (inputs/outputs/metadata).
    result.emit_event = ctx.emit_event
    if storage_seed:
        for key, value in storage_seed.items():
            ctx.storage.seed(key, value)

    def emit_all(name: str, *, node_id: str | None = None,
                 status: str | None = None, **extra: Any) -> None:
        ctx.emit_event(name, node_id=node_id, status=status, **extra)

    emit_all("execution.started")

    from app.telemetry.context import current_execution_id, current_workspace_id
    token_exec = current_execution_id.set(execution_id)
    token_ws = current_workspace_id.set(workspace_id)

    run: asyncio.Task[None] | None = None
    monitor = asyncio.create_task(_monitor_cancel(ctx, cancelled, lambda: run))
    try:
        # Own task handle: shield()/bare awaits detach on cancellation and

        # leave the node graph running after the caller saw "cancelled".
        results_store: NodeResults = dict(initial_results or {})
        run = asyncio.create_task(schedule_graph(
            graph=graph,
            trigger_items=trigger_items,
            ctx=ctx,
            result=result,
            emit=emit_all,
            cancelled=cancelled,
            execute_node=_make_execute_node(
                graph, ctx, result, emit_all, cancelled, credential_resolver, results_store,
                on_node_output=on_node_output,
                single_item_mode=single_item,
            ),
            max_parallelism=max_parallelism,
            initial_results=results_store,
            on_node_output=on_node_output,
        ))
        if workflow_timeout:
            await asyncio.wait_for(run, timeout=workflow_timeout)
        else:
            await run
    except asyncio.TimeoutError:
        cancelled.set()
        ctx._cancelled = True
        result.status = "timeout"
        emit_all("execution.timeout", status="timeout")
    except asyncio.CancelledError:
        cancelled.set()
        ctx._cancelled = True
        result.status = "cancelled"
        emit_all("execution.cancelled", status="cancelled")
    finally:
        # Never leave the graph detached: cancel + bounded drain (a stuck
        # blocking node must not hang shutdown; the cooperative flag plus
        # task.cancel() cover everything that is awaiting).
        if run is not None and not run.done():
            run.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.wait({run}, timeout=5.0)
        monitor.cancel()

    if result.status != "timeout" and (cancelled.is_set() or ctx.is_cancelled()):
        result.status = "cancelled"

    result.finished_at = time.perf_counter()
    result.events = event_queue
    return result


async def _monitor_cancel(
    ctx: NodeContext,
    cancelled: asyncio.Event,
    get_run_task: Callable[[], asyncio.Task | None] | None = None,
) -> None:
    """Flip ctx._cancelled and cancel the running task the moment the shared
    cancel event fires, so awaiting I/O, sleep, or polling loops abort
    immediately instead of hanging until completion."""
    try:
        await cancelled.wait()
    except asyncio.CancelledError:
        return
    ctx._cancelled = True
    if get_run_task is not None:
        task = get_run_task()
        if task is not None and not task.done():
            task.cancel()


def _make_execute_node(
    graph: dict,
    ctx: NodeContext,
    result: ExecutionResult,
    emit: Callable[..., Any],
    cancelled: asyncio.Event,
    credential_resolver: Callable[[dict[str, str]], dict[str, Any]] | None,
    results: NodeResults,
    on_node_output: Callable[[str, Any], Awaitable[None] | None] | None = None,
    single_item_mode: bool = False,
) -> Callable[[str, list[dict[str, Any]] | None], Awaitable[None]]:
    """Build the scheduler's node executor.

    The scheduler decides *when* a node runs; this callback owns *how*: it
    scopes the trace span, tags the current node for telemetry and converts
    every failure into a ``_fail`` record (never letting an exception escape
    into the scheduler task).
    """

    async def execute_node(
        nid: str,
        seed_items: list[dict[str, Any]] | None,
        *,
        results_override: NodeResults | None = None,
        result_override: ExecutionResult | None = None,
    ) -> None:
        gnode = graph[nid]
        node = gnode.node
        active_results = results_override if results_override is not None else results
        active_result = result_override if result_override is not None else result
        from app.telemetry.context import current_node_id
        current_node_id.set(node.id)
        from app.telemetry.tracer import start_trace_span
        node_name = getattr(node, "name", "") or getattr(node, "type", nid)
        try:
            with start_trace_span(
                f"node.{node.type}",
                attributes={
                    "node.id": str(node.id),
                    "node.type": str(node.type),
                    "node.name": str(node_name),
                },
            ):
                await _run_one(
                    graph, gnode.node, gnode, seed_items, active_results, ctx, active_result, emit, cancelled,
                    credential_resolver, single_item_mode=single_item_mode,
                )
        except (asyncio.CancelledError, NodeCancelledError):
            cancelled.set()
            ctx._cancelled = True
            emit("node.failed", node_id=node.id, status="cancelled")
            _add_step(
                active_result, node_id=node.id, node_type=node.type, status="cancelled",
                started_at=datetime.now(UTC).isoformat(), duration_ms=0,
                note="Cancelled during execution.",
            )
            return
        except NodeExecutionError as exc:
            # Errors raised before _run_one's own handlers (e.g. credential
            # resolution) must still fail the run, not vanish into the task.
            exc.node_id = gnode.node.id
            _fail(gnode.node, gnode, active_results, active_result, exc, emit, graph)
        except CredentialError as exc:
            # Missing/foreign/undecryptable credentials are permanent
            # (never retried) and typed, so callers can distinguish them.
            _fail(
                gnode.node, gnode, active_results, active_result,
                NodeExecutionError(
                    exc.message,
                    code=exc.code or "CREDENTIALS_REQUIRED",
                    node_id=gnode.node.id,
                    retryable=False,
                ),
                emit, graph,
            )
        except Exception as exc:  # never let a raw exception escape the task
            _fail(
                gnode.node, gnode, active_results, active_result,
                NodeExecutionError(str(exc), code="NODE_ERROR", node_id=nid), emit, graph,
            )
        if (
            on_node_output is not None
            and results_override is None
            and node.id in active_results
        ):
            try:
                maybe_coro = on_node_output(node.id, active_results[node.id])
                if inspect.isawaitable(maybe_coro):
                    await maybe_coro
            except Exception:
                logger.warning("failed to checkpoint node output for %s", node.id, exc_info=True)

    return execute_node


async def _run_nodes(
    graph: dict,
    trigger_items: list[dict[str, Any]],
    ctx: NodeContext,
    result: ExecutionResult,
    emit: Callable[..., Any],
    cancelled: asyncio.Event,
    credential_resolver: Callable[[dict[str, str]], dict[str, Any]] | None = None,
    max_parallelism: int = DEFAULT_MAX_PARALLELISM,
    initial_results: NodeResults | None = None,
    on_node_output: Callable[[str, Any], Awaitable[None] | None] | None = None,
    single_item_mode: bool = False,
) -> None:
    """Compatibility wrapper around :func:`schedule_graph`.

    ``initial_results`` pre-seeds completed nodes (durable resume): they are
    marked scheduled and their children's dependencies are satisfied without
    re-execution.
    """
    results: NodeResults = dict(initial_results or {})
    await schedule_graph(
        graph=graph,
        trigger_items=trigger_items,
        ctx=ctx,
        result=result,
        emit=emit,
        cancelled=cancelled,
        execute_node=_make_execute_node(
            graph, ctx, result, emit, cancelled, credential_resolver, results,
            on_node_output=on_node_output,
            single_item_mode=single_item_mode,
        ),
        max_parallelism=max_parallelism,
        initial_results=results,
        on_node_output=on_node_output,
    )


_CONNECTOR_PAYLOAD_RESERVED = frozenset(
    {"operation", "params", "body", "timeout_seconds"}
)


def _connector_operation_key(payload: Any) -> str:
    """Return the selected connector operation, falling back to ``execute``."""
    if isinstance(payload, dict):
        return str(payload.get("operation") or "execute")
    return "execute"


def _connector_missing_required_fields(connector: Any, payload: Any) -> set[str]:
    """Required operation fields that are not declared as schema properties.

    These are the generic REST path/body identifiers the panel promotes into
    the form. They are the only fields that need mirroring into ``params``;
    operation fields that already have their own top-level property (for
    example the Postgres connector's ``sql`` field) must not be duplicated.
    """
    try:
        operation = str((payload or {}).get("operation") or "").lower()
        definition = get_connector_registry().get_definition(connector.connector_id)
        if definition is None or not operation:
            return set()
        op = (definition.operations or {}).get(operation)
        if op is None:
            return set()
        schema = op.input_schema or {}
        schema_properties = schema.get("properties") or {}
        required = set(schema.get("required") or [])
        properties = set(schema_properties.keys())
        nested_params = schema_properties.get("params")
        nested_fields: set[str] = set()
        if isinstance(nested_params, dict):
            nested_fields = set((nested_params.get("properties") or {}).keys())
            nested_fields.update(nested_params.get("required") or [])
        optional_fields = {
            name
            for name, prop in schema_properties.items()
            if isinstance(prop, dict) and bool(prop.get("x-mirror-into-params"))
        }
        return (required - properties) | nested_fields | optional_fields
    except Exception:
        return set()


def _normalize_connector_payload(payload: Any, mirror_fields: set[str]) -> dict[str, Any]:
    """Mirror promoted path/body identifiers into a generic connector's params."""
    normalized = dict(payload) if isinstance(payload, dict) else {}
    raw_params = normalized.get("params")
    params = dict(raw_params) if isinstance(raw_params, dict) else {}
    for key in mirror_fields:
        if key in _CONNECTOR_PAYLOAD_RESERVED or key not in normalized:
            continue
        params.setdefault(key, normalized[key])
    if mirror_fields and (params or raw_params is not None):
        normalized["params"] = params
    return normalized


async def _run_via_connector(
    connector: Any,
    node: WorkflowNode,
    gnode: Any,
    results: NodeResults,
    ctx: NodeContext,
    result: ExecutionResult,
    emit: Callable[..., Any],
    input_items: list[dict[str, Any]],
    inputs_capped: list[dict[str, Any]],
    params: Any,
    cancelled: asyncio.Event,
    timeout: float | None,
    max_attempts: int,
    backoff: float,
    retries: int,
    started_wall: str,
    started_mono: float,
) -> None:
    """Execute a node through a registered ConnectorSDK instance.

    The connector's op_execute() receives the resolved parameters as
    its payload and credentials via the context dict.  The result is
    converted to NodeResult format so downstream nodes see the same
    interface regardless of whether a connector or node class ran.
    """
    raw_payload = params.model_dump() if hasattr(params, "model_dump") else dict(params)
    mirror_fields = _connector_missing_required_fields(connector, raw_payload)
    connector_payload = (
        _normalize_connector_payload(raw_payload, mirror_fields)
        if mirror_fields
        else raw_payload
    )
    connector_context: dict[str, Any] = {
        "credentials": ctx.credentials,
        "execution_id": ctx.execution_id,
        "workflow_id": ctx.workflow_id,
        "user_id": ctx.user_id,
        "workspace_id": ctx.workspace_id,
        "input_items": input_items,
    }

    operation_key = _connector_operation_key(connector_payload)
    _current_retries = retries
    while True:
        try:
            op = connector.op_execute(operation_key, connector_payload, connector_context)
            if timeout:
                op = asyncio.wait_for(op, timeout=timeout)
            raw_result = await op
            break
        except asyncio.TimeoutError:
            if timeout is None:
                # No wait_for was applied; an incidental TimeoutError from the
                # operation must propagate instead of being mislabeled.
                raise
            node_error = NodeTimeoutError(node.id, timeout)
            if _current_retries:
                node_error.details = {"retries": _current_retries}
        except NodeCancelledError:
            raise
        except ConnectorError as ce:
            node_error = NodeExecutionError(
                str(ce), code=getattr(ce, "code", "CONNECTOR_ERROR"),
                node_id=node.id, retryable=getattr(ce, "retryable", False),
                details={"retries": _current_retries} if _current_retries else None,
            )
            # Phase 9: preserve the provider's Retry-After so the delay
            # below can honor it instead of the computed backoff.
            if getattr(ce, "retry_after", None) is not None:
                node_error.retry_after = ce.retry_after
        if _current_retries + 1 >= max_attempts or not node_error.retryable:
            raise node_error
        _current_retries += 1
        # Phase 9: when the provider sent Retry-After (Salesforce 429),
        # wait exactly as long as instructed instead of the computed
        # exponential backoff; still capped by MAX_RETRY_BACKOFF_S.
        delay = _retry_delay(backoff, _current_retries, getattr(node_error, "retry_after", None))
        emit("node.retry", node_id=node.id, status="retry",
             attempt=_current_retries, max_attempts=max_attempts,
             retry_after_s=delay, error={"message": str(node_error), "code": node_error.code})
        await asyncio.sleep(delay)
        if cancelled.is_set() or ctx.is_cancelled():
            raise NodeCancelledError(node.id)

    # Convert connector result to NodeResult format
    output = raw_result.get("output", raw_result) if isinstance(raw_result, dict) else raw_result
    if isinstance(output, dict):
        output_items = [output]
    elif isinstance(output, list):
        output_items = output
    else:
        output_items = [{"result": output}]

    node_result = NodeResult(output_items=output_items)
    results[node.id] = {"main": node_result.output_items or []}
    emit("node.completed", node_id=node.id, status="success")
    _add_step(
        result, node_id=node.id, node_type=node.type, status="success",
        started_at=started_wall,
        duration_ms=(time.monotonic() - started_mono) * 1000,
        inputs=inputs_capped,
        outputs=_cap(results[node.id]),
        note=(f"Via connector '{connector.connector_id}'; succeeded after {_current_retries} retries."
              if _current_retries else f"Via connector '{connector.connector_id}'."),
        attempts=_current_retries + 1,
        retries=_current_retries,
    )


async def _run_one(
    graph: dict,
    node: WorkflowNode,
    gnode: Any,
    seed_items: list[dict[str, Any]] | None,
    results: NodeResults,
    ctx: NodeContext,
    result: ExecutionResult,
    emit: Callable[..., Any],
    cancelled: asyncio.Event,
    credential_resolver: Callable[[dict[str, str]], dict[str, Any]] | None = None,
    *,
    single_item_mode: bool = False,
) -> None:
    # Per-node context copy: node_id, credentials and expression_context
    # are mutated below while sibling nodes run concurrently (task-per-
    # node scheduler) - mutating the shared context raced across nodes.
    # Cancellation still propagates: copy shares the _cancel_state holder.
    ctx = copy.copy(ctx)
    # The context carries the running node's id so nodes can
    # identify themselves (events, pause state, per-node KV keys).
    ctx.node_id = node.id
    # Phase 23: a connector is a fallback for node types that have no
    # built-in node class (connector-only integrations). A registered
    # node class always wins, so connectors never override built-ins.
    connector_registry = get_connector_registry()
    node_cls = NODE_REGISTRY.get(node.type)
    if node_cls is None:
        from app.nodes.registry import get as get_node_cls
        node_cls = get_node_cls(node.type)
    connector = None if node_cls is not None else connector_registry.connector_for_node_type(
        node.type, getattr(node, "connector_version", None)
    )
    if node_cls is None and connector is None:
        # A connector pack may have been installed after this worker started.
        # Materialize it from PostgreSQL and retry the registry lookup.
        try:
            from app.services.connector_pack_runtime import ensure_pack_connector

            if ensure_pack_connector(node.type):
                connector = connector_registry.connector_for_node_type(
                    node.type, getattr(node, "connector_version", None)
                )
        except Exception:
            logger.exception("connector pack lazy load failed for %s", node.type)
    if node_cls is None and connector is None:
        pinned_version = str(getattr(node, "connector_version", "") or "").strip()
        if pinned_version:
            # A pinned release implementation is materialized lazily from the
            # immutable release catalog. Never fall back to the active
            # implementation for a different pinned version.
            try:
                from app.db import get_session
                from app.services.connector_releases import load_release_instance

                release_key = connector_registry.find_connector_key_for_node_type(
                    node.type, pinned_version
                ) or connector_registry.find_connector_key_for_node_type(node.type)
                if release_key:
                    release_db = get_session()
                    try:
                        load_release_instance(
                            release_db, release_key, pinned_version,
                            allow_unpublished_current=True,
                        )
                    finally:
                        release_db.close()
                    connector = connector_registry.connector_for_node_type(
                        node.type, pinned_version
                    )
            except Exception:
                logger.exception(
                    "versioned connector lazy load failed for %s@%s",
                    node.type, pinned_version,
                )
    if node_cls is None and connector is None:
        pinned_version = str(getattr(node, "connector_version", "") or "").strip()
        definition = connector_registry.get_definition(node.type)
        if pinned_version:
            msg = f"Connector '{node.type}' version {pinned_version} is unavailable in this worker."
            code = "CONNECTOR_VERSION_UNAVAILABLE"
        elif definition is not None and getattr(definition, "lifecycle_status", "") in ("draft", "coming_soon", "not_implemented"):
            msg = f"Connector '{node.type}' unavailable — implementation pending."
            code = "CONNECTOR_UNAVAILABLE"
        else:
            msg = f"Unknown node type '{node.type}'."
            code = "UNKNOWN_NODE_TYPE"
        error = NodeExecutionError(msg, code=code, node_id=node.id)
        _add_step(
            result, node_id=node.id, node_type=node.type, status="error",
            started_at=datetime.now(UTC).isoformat(), duration_ms=0,
            error=error.to_dict(),
        )
        return _fail(node, gnode, results, result, error, emit, graph)


    failed_parents = {
        parent_id for parent_id in gnode.input_node_ids
        if parent_id in result.node_errors
    }
    if failed_parents:
        # wait_for_one is explicitly allowed to proceed on any live branch;
        # only skip when every input branch has failed.
        parents = set(gnode.input_node_ids)
        if _merge_mode(node) != "wait_for_one" or failed_parents >= parents:
            result.skipped.append(node.id)
            emit("node.completed", node_id=node.id, status="skipped")
            _add_step(
                result, node_id=node.id, node_type=node.type, status="skipped",
                started_at=datetime.now(UTC).isoformat(), duration_ms=0,
                note="Parent node failed; step was not executed.",
            )
            return

    input_items = _gather_input(gnode, results) if gnode.input_connections else (seed_items or [])
    # Inactive-workflow manual runs are previews: only the first item from
    # the upstream array is processed. Active runs keep the full batch.
    if single_item_mode and len(input_items) > 1:
        input_items = input_items[:1]
    if hasattr(result, "inputs"):
        result.inputs[node.id] = input_items

    if gnode.input_connections and not input_items:
        result.skipped.append(node.id)
        emit("node.completed", node_id=node.id, status="skipped")
        _add_step(
            result, node_id=node.id, node_type=node.type, status="skipped",
            started_at=datetime.now(UTC).isoformat(), duration_ms=0,
            note="No input items arrived; step was not executed.",
        )
        return

    # Phase 1: Pin Data (Node Mocking) - bypass live execution if pinned
    pinned_data = getattr(node, "pinned_data", None)
    if pinned_data is not None:
        emit("node.started", node_id=node.id, status="running")
        started_wall = datetime.now(UTC).isoformat()
        started_mono = time.monotonic()
        inputs_capped = _cap(input_items)
        if isinstance(pinned_data, list):
            output_items = pinned_data
        elif isinstance(pinned_data, dict):
            if "main" in pinned_data and isinstance(pinned_data["main"], list):
                output_items = pinned_data["main"]
            else:
                output_items = [pinned_data]
        else:
            output_items = [{"result": pinned_data}]

        results[node.id] = {"main": output_items}
        emit("node.completed", node_id=node.id, status="success")
        _add_step(
            result, node_id=node.id, node_type=node.type, status="success",
            started_at=started_wall,
            duration_ms=(time.monotonic() - started_mono) * 1000,
            inputs=inputs_capped,
            outputs=_cap(results[node.id]),
            note="Using pinned mock data (live execution bypassed).",
            attempts=1,
            retries=0,
        )
        return

    emit("node.started", node_id=node.id, status="running")
    started_wall = datetime.now(UTC).isoformat()
    started_mono = time.monotonic()
    inputs_capped = _cap(input_items)


    budget = retry_budget(node.settings)
    retries: int = 0
    timeout = float(node.settings.get("timeout_seconds", 0)) or None

    if node.credentials and credential_resolver is not None:
        ctx.credentials = credential_resolver(node.credentials)
    else:
        ctx.credentials = {}
    # Phase 8: store the resolver on the context so sub-workflow nodes
    # can propagate credential resolution to child executions.
    ctx._credential_resolver = credential_resolver
    # Build node name→id mapping for $('Node Name') expressions (cached per
    # execution on the context; fall back for direct _run_nodes callers).
    node_name_map = ctx._node_name_map
    if node_name_map is None:
        node_name_map = expressions.build_node_name_map(graph)
        ctx._node_name_map = node_name_map
    context = expressions.build_context(
        input_items, results, ctx.workflow_id, ctx.execution_id, ctx.credentials,
        ctx.env_vars, node_name_map,
    )

    # Phase 23: connector routing — a connector registered for a
    # connector-only node type executes via op_execute() instead of a
    # node class. It receives the resolved params as its payload and
    # credentials via the context dict.
    if connector is not None:
        raw_op = (node.parameters or {}).get("operation", "")
        is_bulk = raw_op == "bulk"
        # Batch-aware per-item execution for loop scenarios: when input is a
        # batch of items (e.g., after Loop/Split), run the connector once per
        # item with per-item $json resolution, aggregating outputs. Bulk ops
        # remain single-call (they expect a batch).
        if len(input_items) > 1 and not is_bulk:
            all_outputs: list[dict[str, Any]] = []
            item_total = len(input_items)
            untraced_items = 0
            untraced_samples: list[dict[str, Any]] = []
            for item_index, single_item in enumerate(input_items, 1):
                item_started = time.monotonic()
                per_ctx = dict(context)
                if isinstance(single_item, dict) and "json" in single_item and isinstance(single_item["json"], dict):
                    per_ctx["$json"] = single_item["json"]
                else:
                    per_ctx["$json"] = single_item
                per_params = expressions.resolve(node.parameters, per_ctx)
                if cancelled.is_set() or ctx.is_cancelled():
                    raise NodeCancelledError(node.id)
                per_payload = per_params if isinstance(per_params, dict) else {}
                per_mirror_fields = _connector_missing_required_fields(connector, per_payload)
                connector_payload = (
                    _normalize_connector_payload(per_payload, per_mirror_fields)
                    if per_mirror_fields
                    else per_payload
                )
                connector_context: dict[str, Any] = {
                    "credentials": ctx.credentials,
                    "execution_id": ctx.execution_id,
                    "workflow_id": ctx.workflow_id,
                    "user_id": ctx.user_id,
                    "workspace_id": ctx.workspace_id,
                    "input_items": [single_item],
                }
                # Per-item retry loop (mirrors _run_via_connector)
                _retries = 0
                item_error: NodeExecutionError | None = None
                operation_key = _connector_operation_key(connector_payload)
                while True:
                    try:
                        op = connector.op_execute(operation_key, connector_payload, connector_context)
                        if timeout:
                            op = asyncio.wait_for(op, timeout=timeout)
                        raw_result = await op
                        break
                    except asyncio.TimeoutError:
                        node_error = NodeTimeoutError(node.id, timeout or 0.0)
                        item_error = node_error
                        if _retries:
                            node_error.details = {"retries": _retries}
                    except NodeCancelledError:
                        raise
                    except ConnectorError as ce:
                        node_error = NodeExecutionError(
                            str(ce), code=getattr(ce, "code", "CONNECTOR_ERROR"),
                            node_id=node.id, retryable=getattr(ce, "retryable", False),
                            details={"retries": _retries} if _retries else None,
                        )
                        item_error = node_error
                        if getattr(ce, "retry_after", None) is not None:
                            node_error.retry_after = ce.retry_after
                    if _retries + 1 >= budget.max_attempts or not node_error.retryable:
                        if node.settings.get("continue_on_error"):
                            all_outputs.append({"$error": node_error.to_dict(), "success": False, "item": single_item})
                            raw_result = None
                            break
                        raise node_error
                    _retries += 1
                    delay = _retry_delay(budget.backoff_s, _retries, getattr(node_error, "retry_after", None))
                    emit("node.retry", node_id=node.id, status="retry",
                         attempt=_retries, max_attempts=budget.max_attempts,
                         retry_after_s=delay, error={"message": str(node_error), "code": node_error.code})
                    await asyncio.sleep(delay)
                    if cancelled.is_set() or ctx.is_cancelled():
                        raise NodeCancelledError(node.id)
                if raw_result is None:
                    if item_index <= MAX_INDIVIDUAL_TRACE_ITEMS:
                        _add_step(
                            result, node_id=node.id, node_type=node.type, status="error",
                            started_at=datetime.now(UTC).isoformat(),
                            duration_ms=(time.monotonic() - item_started) * 1000,
                            inputs=_cap({"main": [single_item]}),
                            outputs=_cap({"main": []}),
                            error={"message": str(item_error) if item_error else f"Record {item_index} failed"},
                            note=f"Record {item_index}/{item_total} failed; continuing.",
                            attempts=_retries + 1,
                            retries=_retries,
                            item_index=item_index,
                            item_total=item_total,
                        )
                    else:
                        untraced_items += 1
                        if len(untraced_samples) < 5:
                            untraced_samples.append(single_item)
                    continue  # error already recorded as item when continue_on_error
                output = raw_result.get("output", raw_result) if isinstance(raw_result, dict) else raw_result
                if isinstance(output, dict):
                    output_items = [output]
                elif isinstance(output, list):
                    output_items = output
                else:
                    output_items = [{"result": output}]
                # Preserve original item's fields (e.g., email) alongside connector result
                # so downstream IF/Create can still reference {{ $json.email }}
                merged_items = []
                for out in output_items:
                    if isinstance(out, dict) and isinstance(single_item, dict):
                        merged = {**single_item, **out}
                        # If single_item was {"json": {"email": ...}} wrapped, unwrap for downstream
                        if "json" in single_item and isinstance(single_item["json"], dict) and "email" not in merged:
                            merged["email"] = single_item["json"].get("email")
                        merged_items.append(merged)
                    else:
                        merged_items.append(out)
                all_outputs.extend(merged_items)
                if item_index <= MAX_INDIVIDUAL_TRACE_ITEMS:
                    _add_step(
                        result, node_id=node.id, node_type=node.type, status="success",
                        started_at=datetime.now(UTC).isoformat(),
                        duration_ms=(time.monotonic() - item_started) * 1000,
                        inputs=_cap({"main": [single_item]}),
                        outputs=_cap({"main": merged_items}),
                        note=f"Record {item_index}/{item_total} via connector '{connector.connector_id}'.",
                        attempts=_retries + 1,
                        retries=_retries,
                        item_index=item_index,
                        item_total=item_total,
                    )
                else:
                    untraced_items += 1
                    if len(untraced_samples) < 5:
                        untraced_samples.append(single_item)
                    if item_index % 100 == 0 or item_index == item_total:
                        emit(
                            "node.progress",
                            node_id=node.id,
                            status="running",
                            processed=item_index,
                            total=item_total,
                        )
            if untraced_items:
                _add_step(
                    result, node_id=node.id, node_type=node.type, status="success",
                    started_at=datetime.now(UTC).isoformat(),
                    duration_ms=0,
                    inputs=_cap({"main": untraced_samples}),
                    outputs=_cap({"main": untraced_samples}),
                    note=(
                        f"Record trace limited to {MAX_INDIVIDUAL_TRACE_ITEMS}/{item_total} items; "
                        f"{untraced_items} further records completed but are not individually traced."
                    ),
                    item_total=item_total,
                )
            results[node.id] = {"main": all_outputs}
            emit("node.completed", node_id=node.id, status="success")
            return
        params = expressions.resolve(node.parameters, context)
        try:
            await _run_via_connector(
                connector, node, gnode, results, ctx, result, emit,
                input_items, inputs_capped, params, cancelled, timeout,
                budget.max_attempts, budget.backoff_s, retries, started_wall, started_mono,
            )
        except (NodeCancelledError, asyncio.CancelledError):
            cancelled.set()
            emit("node.failed", node_id=node.id, status="cancelled")
            _add_step(
                result, node_id=node.id, node_type=node.type, status="cancelled",
                started_at=started_wall,
                duration_ms=(time.monotonic() - started_mono) * 1000,
                inputs=inputs_capped,
                note="Cancelled before/during connector execution.",
            )
        except NodeExecutionError as exc:
            exc.node_id = node.id
            conn_retries = int((exc.details or {}).get("retries") or 0)
            total_retries = retries + conn_retries
            _fail(
                node, gnode, results, result, exc, emit, graph,
                step_wall_started=started_wall, step_mono_started=started_mono, step_inputs=inputs_capped,
                attempts=budget.max_attempts if total_retries else 1,
                retries=total_retries,
                note=(
                    f"Failed {budget.max_attempts} attempt(s); {total_retries} failed"
                    f" retr{'y' if total_retries == 1 else 'ies'} before this error."
                    if total_retries else None
                ),
            )
        return

    assert node_cls is not None  # connector branch above returned when no node class exists
    # Phase 8: the engine context is exposed to self-resolving nodes so
    # they can extend it per evaluation ($node/$env stay reachable while
    # $json / $iterations evolve inside e.g. a loop).
    ctx.expression_context = context
    node_instance = node_cls()

    # Per-item execution for multi-item inputs:
    # When a Split/Loop fans out items, downstream nodes should process
    # each item individually with its own $json context. Self-resolving
    # nodes (IF, LoopWhile) already handle this internally.
    #
    # Each processed item gets its own trace row (inputs, outputs, status and
    # a searchable "Record i/N" note). MAX_INDIVIDUAL_TRACE_ITEMS bounds the
    # pathological case; the untraced remainder is reported in one explicit
    # summary row rather than an opaque batch row.
    if (
        len(input_items) > 1
        and not node_instance.resolves_own_expressions
        and node_instance.output_handles == ["main"]
        and node.type not in ("split", "loop", "loop_over_items", "loop_while", "aggregate", "merge", "pagination", "sub_workflow")
    ):
        all_output_items: list[dict[str, Any]] = []
        item_total = len(input_items)
        untraced_items = 0
        untraced_samples: list[dict[str, Any]] = []

        raw_item_conc = node.settings.get("item_concurrency")
        if raw_item_conc is not None:
            try:
                item_concurrency = max(1, min(int(raw_item_conc), 20))
            except (TypeError, ValueError):
                item_concurrency = 1
        elif node.type == "http_request":
            item_concurrency = 5
        else:
            item_concurrency = 1

        async def _exec_single_item(
            idx: int, single_item: dict[str, Any]
        ) -> tuple[NodeResult | None, str | None, int, float]:
            per_context = dict(context)
            per_context["$json"] = single_item
            per_started = time.monotonic()
            item_retries = 0
            per_result = None
            per_error_message: str | None = None
            while True:
                try:
                    per_raw_params = expressions.resolve(node.parameters, per_context)
                    per_params = node_instance.build_params(per_raw_params)
                    per_result = await _run_attempt(
                        node_cls, ctx, per_params, [single_item], cancelled, timeout, node.id,
                    )
                    break
                except (NodeCancelledError, asyncio.CancelledError):
                    raise
                except NodeExecutionError as exc:
                    if item_retries + 1 >= budget.max_attempts or not exc.retryable:
                        if not node.settings.get("continue_on_error"):
                            raise
                        per_error_message = str(exc)
                        per_result = NodeResult(
                            output_items=[{
                                "$error": exc.to_dict(),
                                "success": False,
                                "item": single_item,
                            }],
                            metadata={"_item_error": True},
                        )
                        break
                    item_retries += 1
                    delay = _retry_delay(budget.backoff_s, item_retries, getattr(exc, "retry_after", None))
                    emit(
                        "node.retry",
                        node_id=node.id,
                        status="retry",
                        attempt=item_retries,
                        max_attempts=budget.max_attempts,
                        retry_after_s=delay,
                        error={"message": str(exc), "code": exc.code},
                    )
                    await asyncio.sleep(delay)
                    if cancelled.is_set() or ctx.is_cancelled():
                        raise NodeCancelledError(node.id)
                except Exception as exc:
                    # Unexpected exceptions are not retried in the single-item
                    # path either, but continue_on_error must still preserve
                    # the item instead of collapsing the whole batch to one
                    # synthetic error.
                    if not node.settings.get("continue_on_error"):
                        raise
                    wrapped = NodeExecutionError(
                        str(exc), code="NODE_ERROR", node_id=node.id, retryable=False
                    )
                    per_error_message = str(wrapped)
                    per_result = NodeResult(
                        output_items=[{
                            "$error": wrapped.to_dict(),
                            "success": False,
                            "item": single_item,
                        }],
                        metadata={"_item_error": True},
                    )
                    break
            return per_result, per_error_message, item_retries, (time.monotonic() - per_started) * 1000

        def _record_item_outcome(
            idx: int,
            single_item: dict[str, Any],
            per_result: NodeResult | None,
            per_error_message: str | None,
            item_retries: int,
            per_elapsed: float,
        ) -> bool:
            nonlocal untraced_items
            if per_result is not None and per_result.metadata.get("waiting_approval"):
                all_output_items.extend(per_result.output_items or [])
                results[node.id] = {"main": all_output_items}
                result.paused = True
                result.paused_node_id = node.id
                result.pause_info = dict(per_result.metadata)
                emit("node.waiting_approval", node_id=node.id, status="waiting_approval")
                _add_step(
                    result, node_id=node.id, node_type=node.type,
                    status="waiting_approval",
                    started_at=datetime.now(UTC).isoformat(),
                    duration_ms=per_elapsed,
                    inputs=_cap({"main": [single_item]}),
                    outputs=_cap({"main": per_result.output_items or []}),
                    note=(
                        str(per_result.metadata.get("message") or "")
                        or "Execution paused for approval."
                    ),
                    item_index=idx + 1,
                    item_total=item_total,
                )
                return True

            is_err_item = bool(per_result is not None and per_result.metadata.get("_item_error"))
            if per_result is not None and per_result.output_items:
                all_output_items.extend(per_result.output_items)

            if idx < MAX_INDIVIDUAL_TRACE_ITEMS:
                if per_result is not None and not is_err_item:
                    _add_step(
                        result, node_id=node.id, node_type=node.type, status="success",
                        started_at=datetime.now(UTC).isoformat(),
                        duration_ms=per_elapsed,
                        inputs=_cap({"main": [single_item]}),
                        outputs=_cap({"main": per_result.output_items or []}),
                        note=f"Record {idx + 1}/{item_total}.",
                        attempts=item_retries + 1,
                        retries=item_retries,
                        item_index=idx + 1,
                        item_total=item_total,
                    )
                else:
                    # continue_on_error: keep the failure in the trace so a
                    # "successful" batch is not silently missing items.
                    _add_step(
                        result, node_id=node.id, node_type=node.type, status="error",
                        started_at=datetime.now(UTC).isoformat(),
                        duration_ms=per_elapsed,
                        inputs=_cap({"main": [single_item]}),
                        outputs=_cap({"main": []}),
                        error={"message": per_error_message or f"Record {idx + 1} failed"},
                        note=f"Record {idx + 1}/{item_total} failed; continuing.",
                        attempts=item_retries + 1,
                        retries=item_retries,
                        item_index=idx + 1,
                        item_total=item_total,
                    )
            else:
                untraced_items += 1
                if len(untraced_samples) < 5:
                    untraced_samples.append(single_item)
                if (idx + 1) % 100 == 0 or (idx + 1) == item_total:
                    emit(
                        "node.progress",
                        node_id=node.id,
                        status="running",
                        processed=idx + 1,
                        total=item_total,
                    )
            return False

        if item_concurrency <= 1:
            for idx, single_item in enumerate(input_items):
                per_result, per_error_message, item_retries, per_elapsed = await _exec_single_item(idx, single_item)
                paused_now = _record_item_outcome(
                    idx, single_item, per_result, per_error_message, item_retries, per_elapsed
                )
                if paused_now:
                    return
                if cancelled.is_set() or ctx.is_cancelled():
                    raise NodeCancelledError(node.id)
        else:
            item_sem = asyncio.Semaphore(item_concurrency)
            window_size = max(item_concurrency * 4, 20)

            async def _exec_guarded(idx: int, single_item: dict[str, Any]) -> Any:
                async with item_sem:
                    if cancelled.is_set() or ctx.is_cancelled():
                        raise NodeCancelledError(node.id)
                    return await _exec_single_item(idx, single_item)

            for start in range(0, item_total, window_size):
                if cancelled.is_set() or ctx.is_cancelled():
                    raise NodeCancelledError(node.id)
                end = min(start + window_size, item_total)
                outcomes = await asyncio.gather(
                    *(_exec_guarded(idx, input_items[idx]) for idx in range(start, end)),
                    return_exceptions=True,
                )
                for offset, outcome in enumerate(outcomes):
                    idx = start + offset
                    if isinstance(outcome, BaseException):
                        raise outcome
                    per_result, per_error_message, item_retries, per_elapsed = outcome
                    paused_now = _record_item_outcome(
                        idx, input_items[idx], per_result, per_error_message, item_retries, per_elapsed
                    )
                    if paused_now:
                        return
                if cancelled.is_set() or ctx.is_cancelled():
                    raise NodeCancelledError(node.id)

        if untraced_items:
            _add_step(
                result, node_id=node.id, node_type=node.type, status="success",
                started_at=datetime.now(UTC).isoformat(),
                duration_ms=0,
                inputs=_cap({"main": untraced_samples}),
                outputs=_cap({"main": untraced_samples}),
                note=(
                    f"Record trace limited to {MAX_INDIVIDUAL_TRACE_ITEMS}/{item_total} items; "
                    f"{untraced_items} further records completed but are not individually traced."
                ),
                item_total=item_total,
            )

        results[node.id] = {"main": all_output_items}
        emit("node.completed", node_id=node.id, status="success")
        return

    if node_instance.resolves_own_expressions:
        raw_params = node.parameters
    else:
        raw_params = expressions.resolve(node.parameters, context)
    params = node_instance.build_params(raw_params)

    # Phase 8: idempotency — for nodes declared idempotent, check the
    # KV store before execution and cache the result on success.  The
    # key is a hash of (workflow_id, execution_id, node_id, params)
    # so the same node with different parameters is not confused.
    _idem_key: str | None = None
    if node_instance.idempotency == "idempotent":
        _idem_key = _idempotency_key(ctx.workflow_id, ctx.execution_id, node.id, raw_params)
        cached = await ctx.storage.get(_idem_key)
        if cached is not None:
            results[node.id] = cached
            emit("node.completed", node_id=node.id, status="success", cached=True)
            _add_step(
                result, node_id=node.id, node_type=node.type, status="success",
                started_at=started_wall,
                duration_ms=(time.monotonic() - started_mono) * 1000,
                inputs=inputs_capped,
                outputs=_cap(cached),
                note="Idempotent cache hit; skipped re-execution.",
            )
            return

    try:
        while True:
            try:
                node_result = await _run_attempt(
                    node_cls, ctx, params, input_items, cancelled, timeout, node.id,
                )
                break
            except NodeExecutionError as exc:
                if retries + 1 >= budget.max_attempts or not exc.retryable:
                    raise
                retries += 1
                delay = _retry_delay(budget.backoff_s, retries, getattr(exc, "retry_after", None))
                emit("node.retry", node_id=node.id, status="retry",
                     attempt=retries, max_attempts=budget.max_attempts,
                     retry_after_s=delay, error=exc.to_dict())
                await asyncio.sleep(delay)
                if cancelled.is_set() or ctx.is_cancelled():
                    raise NodeCancelledError(node.id)

        if node_result.metadata.get("waiting_approval"):
            results[node.id] = {"main": node_result.output_items or []}
            result.paused = True
            result.paused_node_id = node.id
            result.pause_info = dict(node_result.metadata)
            emit("node.waiting_approval", node_id=node.id, status="waiting_approval")
            _add_step(
                result, node_id=node.id, node_type=node.type,
                status="waiting_approval",
                started_at=started_wall,
                duration_ms=(time.monotonic() - started_mono) * 1000,
                inputs=inputs_capped,
                outputs=_cap(results[node.id]),
                note=(
                    str(node_result.metadata.get("message") or "")
                    or "Execution paused for approval."
                ),
                attempts=retries + 1,
                retries=retries,
            )
            return

        if node_result.output_by_handle is not None:
            results[node.id] = node_result.output_by_handle
        else:
            results[node.id] = {"main": node_result.output_items or []}
        # Phase 8: cache the result for idempotent nodes so subsequent
        # runs with the same parameters skip re-execution.
        if _idem_key is not None:
            await ctx.storage.set(_idem_key, results[node.id])
        emit("node.completed", node_id=node.id, status="success")
        batch_note = None
        batch_meta = node_result.metadata or {}
        if batch_meta.get("batches"):
            batch_note = (
                f"Processed {batch_meta.get('processed', 0)} item(s) in "
                f"{len(batch_meta['batches'])} batch(es) of {batch_meta.get('batch_size')}."
            )
        _add_step(
            result, node_id=node.id, node_type=node.type, status="success",
            started_at=started_wall,
            duration_ms=(time.monotonic() - started_mono) * 1000,
            inputs=inputs_capped,
            outputs=_cap(results[node.id]),
            note=(batch_note or (
                f"Succeeded after {retries} retr{'y' if retries == 1 else 'ies'}."
                if retries > 0 else None
            )),
            attempts=retries + 1,
            retries=retries,
        )
    except (NodeCancelledError, asyncio.CancelledError):
        cancelled.set()
        emit("node.failed", node_id=node.id, status="cancelled")
        _add_step(
            result, node_id=node.id, node_type=node.type, status="cancelled",
            started_at=started_wall,
            duration_ms=(time.monotonic() - started_mono) * 1000,
            inputs=inputs_capped,
            note="Cancelled before/during execution.",
        )
    except NodeExecutionError as exc:
        exc.node_id = node.id
        _fail(
            node, gnode, results, result, exc, emit, graph,
            step_wall_started=started_wall, step_mono_started=started_mono, step_inputs=inputs_capped,
            attempts=retries + 1, retries=retries,
            note=(
                f"Failed {budget.max_attempts} attempt(s); {retries} failed"
                f" retr{'y' if retries == 1 else 'ies'} before this error."
                if retries > 0 else None
            ),
        )
    except Exception as exc:  # any unexpected failure becomes a typed error
        _fail(
            node, gnode, results, result,
            NodeExecutionError(str(exc), code="NODE_ERROR", node_id=node.id), emit, graph,
            step_wall_started=started_wall, step_mono_started=started_mono, step_inputs=inputs_capped,
            attempts=retries + 1, retries=retries,
            note=(f"Failed {budget.max_attempts} attempt(s); {retries} failed"
                  f" retr{'y' if retries == 1 else 'ies'} before this error."
                  if retries > 0 else None),
        )


async def _run_attempt(
    node_cls: Any, ctx: NodeContext, params: Any, input_items: list[dict],
    cancelled: asyncio.Event, timeout: float | None, node_id: str,
) -> NodeResult:
    if timeout:
        try:
            return await asyncio.wait_for(
                _run_with_cancellation(node_cls(), ctx, params, input_items, cancelled),
                timeout=timeout,
            )
        except asyncio.TimeoutError:
            raise NodeTimeoutError(node_id, timeout)
    return await _run_with_cancellation(node_cls(), ctx, params, input_items, cancelled)


async def _run_with_cancellation(
    node_instance: Any, ctx: NodeContext, params: Any, input_items: list[dict], cancelled: asyncio.Event,
) -> NodeResult:
    if cancelled.is_set() or ctx.is_cancelled():
        raise NodeCancelledError()
    return await node_instance.run(ctx, params, input_items)


def _gather_input(gnode: Any, results: NodeResults) -> list[dict[str, Any]]:
    """Merge items from all parent edges, respecting source handles (spec 8.2 combine)."""
    merged: list[dict[str, Any]] = []
    for parent_id, source_handle in gnode.input_connections:
        by_handle = results.get(parent_id, {})
        merged.extend(by_handle.get(source_handle, []))
    return merged


def _fail(
    node: WorkflowNode,
    gnode: Any,
    results: NodeResults,
    result: ExecutionResult,
    error: NodeExecutionError,
    emit: Callable[..., Any],
    graph: dict,
    *,
    step_wall_started: str | None = None,
    step_mono_started: float | None = None,
    step_inputs: list[dict[str, Any]] | None = None,
    note: str | None = None,
    attempts: int = 1,
    retries: int = 0,
) -> None:
    now = datetime.now(UTC).isoformat()
    started_at = step_wall_started if step_wall_started is not None else now
    duration_ms = (time.monotonic() - step_mono_started) * 1000 if step_mono_started is not None else 0.0
    emit("node.failed", node_id=node.id, status="error", error=error.to_dict())

    if node.settings.get("continue_on_error"):
        # Execution continues; the $error item flows downstream (spec 8.3).
        results[node.id] = {"main": [{"$error": error.to_dict()}]}
        emit("node.completed", node_id=node.id, status="success")
        _add_step(
            result, node_id=node.id, node_type=node.type, status="error",
            started_at=started_at, duration_ms=duration_ms,
            inputs=step_inputs, outputs=_cap(results[node.id]), error=error.to_dict(),
            note=note, attempts=max(1, attempts), retries=max(0, retries),
        )
    else:
        result.node_errors[node.id] = error
        result.error = error
        _add_step(
            result, node_id=node.id, node_type=node.type, status="error",
            started_at=started_at, duration_ms=duration_ms,
            inputs=step_inputs, outputs=_cap(results.get(node.id)), error=error.to_dict(),
            note=note, attempts=max(1, attempts), retries=max(0, retries),
        )
        for child in _descendants(graph, gnode):
            # In parallel mode a descendant may still be fed by another
            # live branch (wait_for_one, or a sibling parent): only
            # pre-skip it when every parent has failed. Already-run
            # nodes are never retro-skipped.
            if child in result.skipped or child in results:
                continue
            parents = graph[child].input_node_ids
            if not parents or any(p not in result.node_errors for p in parents):
                continue
            result.skipped.append(child)
            _add_step(
                result, node_id=child, node_type=graph[child].node.type, status="skipped",
                started_at=now, duration_ms=0,
                note=f"Parent node '{node.id}' failed; step was not executed.",
            )


def _descendants(graph: dict, gnode: Any) -> list[str]:
    """All transitive downstream node ids (marked skipped on failure)."""
    seen: set[str] = set()
    stack = list(gnode.output_node_ids)
    while stack:
        nid = stack.pop()
        if nid in seen:
            continue
        seen.add(nid)
        stack.extend(graph[nid].output_node_ids)
    return list(seen)


def _idempotency_key(workflow_id: str, execution_id: str, node_id: str, params: Any) -> str:
    """Deterministic key for idempotency caching.  The key covers the
    workflow, execution, node identity and resolved parameters so the
    same node with different inputs is not confused."""
    raw = json.dumps(
        {"wf": workflow_id, "exec": execution_id, "node": node_id, "params": params},
        sort_keys=True, default=str,
    )
    return f"idem:{hashlib.sha256(raw.encode()).hexdigest()[:32]}"
