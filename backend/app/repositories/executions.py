"""Execution read model: scoped, filtered, searchable execution history.

The SQL here is the single home for execution-list queries. It is a pure
persistence seam: no HTTP exceptions, no commits, no flushes. Callers pass
the workflow ids they are allowed to see and translate bad input themselves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, cast as _typing_cast

from sqlalchemy import Select, String, and_, cast, func, or_, select, text
from sqlalchemy.orm import Session, defer
from sqlalchemy.sql.base import Executable
from sqlalchemy.sql.selectable import SelectBase

from app.models import Execution, User
from app.models.monitoring_telemetry import (
    ApiRequestTelemetry,
    ExecutionRetryHistory,
    ExecutionStep,
)
from app.models.workflow import WorkflowRecord
from app.services.telemetry_service import parse_datetime_query

logger = logging.getLogger("repositories.executions")

STATUS_FILTER_GROUPS: dict[str, tuple[str, ...]] = {
    "failed": ("failed", "error", "timeout"),
    "running": ("running", "queued", "waiting_approval", "waiting_auth"),
    "cancelled": ("cancelled", "cancelling"),
}

SORT_COLUMNS = {
    "started_at": Execution.started_at,
    "duration_ms": Execution.duration_ms,
    "records_processed": Execution.records_processed,
    "status": Execution.status,
    "id": Execution.id,
}


@dataclass(frozen=True, slots=True)
class ExecutionFilters:
    """Filters accepted by the execution list endpoint.

    Dates are parsed by the API layer so the repository stays free of HTTP
    error handling; both bounds are inclusive (``>=`` / ``<=``).
    """

    workflow_id: str | None = None
    status: str | None = None
    connector: str | None = None
    source_object: str | None = None
    destination_object: str | None = None
    http_status: int | None = None
    error_type: str | None = None
    trigger: str | None = None
    search: str | None = None
    include_children: bool = False
    started_after: datetime | None = None
    started_before: datetime | None = None


_HEAVY_EXECUTION_COLUMNS = (
    "workflow_data",
    "trigger_data",
    "results",
    "results_preview",
    "node_statuses",
    "trace",
    "error",
    "pause_state",
)


def _execution_load_options(*keep: str) -> tuple[Any, ...]:
    """Defer heavy JSON columns not explicitly needed by a read endpoint."""
    kept = set(keep)
    return tuple(
        defer(getattr(Execution, name))
        for name in _HEAVY_EXECUTION_COLUMNS
        if name not in kept
    )


_CORE_EXECUTION_OPTIONS = _execution_load_options()
_WORKFLOW_DATA_EXECUTION_OPTIONS = _execution_load_options("workflow_data")
_WITHOUT_TRACE_EXECUTION_OPTIONS = _execution_load_options(
    "workflow_data", "results_preview", "node_statuses", "error", "pause_state"
)
_RESULTS_EXECUTION_OPTIONS = _execution_load_options("results", "node_statuses")
_TRACE_EXECUTION_OPTIONS = _execution_load_options("trace")
_TRANSACTION_EXECUTION_OPTIONS = _execution_load_options(
    "workflow_data", "results_preview"
)


class ExecutionRepository:
    """Read queries for ``Execution`` rows."""

    def __init__(self, db: Session) -> None:
        self._db = db

    def get(self, execution_id: str) -> Execution | None:
        """Load one execution by id, including its snapshot/trace columns."""
        return self._db.get(Execution, execution_id)

    def get_light(self, execution_id: str) -> Execution | None:
        """Load one execution without its (potentially huge) results payload."""
        return self._db.get(
            Execution, execution_id, options=[defer(Execution.results)]
        )

    def get_core(self, execution_id: str) -> Execution | None:
        """Load scalar execution metadata without any heavy JSON payloads."""
        return self._db.get(Execution, execution_id, options=_CORE_EXECUTION_OPTIONS)

    def get_with_workflow_data(self, execution_id: str) -> Execution | None:
        """Load execution metadata plus only the workflow snapshot."""
        return self._db.get(
            Execution, execution_id, options=_WORKFLOW_DATA_EXECUTION_OPTIONS
        )

    def get_without_trace(self, execution_id: str) -> Execution | None:
        """Load interactive detail payload without the trace/results blobs."""
        return self._db.get(
            Execution, execution_id, options=_WITHOUT_TRACE_EXECUTION_OPTIONS
        )

    def get_with_results(self, execution_id: str) -> Execution | None:
        """Load execution metadata, full results and node statuses only."""
        return self._db.get(
            Execution, execution_id, options=_RESULTS_EXECUTION_OPTIONS
        )

    def get_with_trace(self, execution_id: str) -> Execution | None:
        """Load execution metadata plus only the stored trace."""
        return self._db.get(Execution, execution_id, options=_TRACE_EXECUTION_OPTIONS)

    def get_for_transaction(self, execution_id: str) -> Execution | None:
        """Load execution metadata, workflow snapshot and results preview."""
        return self._db.get(
            Execution, execution_id, options=_TRANSACTION_EXECUTION_OPTIONS
        )

    def get_results_value(self, execution_id: str) -> dict[str, Any] | None:
        """Fetch only ``executions.results`` for one row."""
        return self._db.scalar(
            select(Execution.results).where(Execution.id == execution_id)
        )

    def get_trace_value(self, execution_id: str) -> list[dict[str, Any]] | None:
        """Fetch only ``executions.trace`` for one row."""
        return self._db.scalar(
            select(Execution.trace).where(Execution.id == execution_id)
        )

    def list_trace_metadata(self, execution_id: str) -> list[Any]:
        """Return compact trace fields without transferring node payloads.

        Transaction cards only need grouping/timing/status metadata. On
        PostgreSQL each trace element is projected server-side so multi-MB
        stored inputs/outputs never reach Python; other dialects fall back
        to a full trace scan for test/local compatibility.
        """
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql":
            rows = self._db.execute(
                text(
                    """
                    SELECT elem->>'node_id' AS node_id,
                           elem->>'node_type' AS node_type,
                           elem->>'status' AS status,
                           elem->>'started_at' AS started_at,
                           elem->>'duration_ms' AS duration_ms,
                           elem->>'error' AS error_text,
                           elem->>'error_message' AS error_message,
                           elem->>'note' AS note
                    FROM executions
                    CROSS JOIN LATERAL jsonb_array_elements(
                        COALESCE(executions.trace::jsonb, '[]'::jsonb)
                    ) AS elem
                    WHERE executions.id = :execution_id
                    """
                ),
                {"execution_id": execution_id},
            ).mappings().all()
            metadata: list[dict[str, Any]] = []
            for row in rows:
                error_text = row["error_text"]
                error: Any = None
                if error_text and error_text != "null":
                    try:
                        error = json.loads(error_text)
                    except Exception:
                        error = error_text
                metadata.append({
                    "node_id": row["node_id"],
                    "node_type": row["node_type"],
                    "status": row["status"],
                    "started_at": row["started_at"],
                    "duration_ms": row["duration_ms"],
                    "error": error,
                    "error_message": row["error_message"],
                    "note": row["note"],
                })
            return metadata
        trace = self.get_trace_value(execution_id) or []
        return [
            {
                key: step.get(key)
                for key in (
                    "node_id",
                    "node_type",
                    "status",
                    "started_at",
                    "duration_ms",
                    "error",
                    "error_message",
                    "note",
                )
            }
            for step in trace
            if isinstance(step, dict)
        ]

    def get_node_output(
        self, execution_id: str, node_id: str
    ) -> tuple[bool, Any]:
        """Fetch one node's stored output without decoding sibling outputs.

        On PostgreSQL the JSON path is evaluated in-database so a multi-MB
        results envelope is never transferred or decoded for one node.
        """
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql":
            value = self._db.scalar(
                select(Execution.results["outputs"][node_id]).where(
                    Execution.id == execution_id
                )
            )
            return value is not None, value
        results = self.get_results_value(execution_id)
        outputs = results.get("outputs") if isinstance(results, dict) else None
        if isinstance(outputs, dict) and node_id in outputs:
            return True, outputs[node_id]
        return False, None

    def count_error_types(
        self, workflow_ids: Iterable[str]
    ) -> list[tuple[str, int]]:
        """Observed error categories, most frequent first, scoped to workflows."""
        ids = list(workflow_ids)
        if not ids:
            return []

        rows = self._db.execute(
            select(Execution.error_type, func.count(Execution.id))
            .where(
                Execution.workflow_id.in_(ids),
                Execution.error_type.is_not(None),
            )
            .group_by(Execution.error_type)
            .order_by(func.count(Execution.id).desc(), Execution.error_type.asc())
        ).all()
        return [
            (str(error_type), int(count))
            for error_type, count in rows
            if error_type
        ]

    def list_steps(
        self,
        execution_id: str,
        *,
        include_payload: bool = True,
        offset: int = 0,
        limit: int | None = None,
    ) -> list[ExecutionStep]:
        """Structured step telemetry for one execution, in DAG order."""
        stmt = (
            select(ExecutionStep)
            .where(ExecutionStep.execution_id == execution_id)
            .order_by(ExecutionStep.sequence_number.asc())
        )
        if not include_payload:
            stmt = stmt.options(
                defer(ExecutionStep.inputs),
                defer(ExecutionStep.outputs),
                defer(ExecutionStep.error_details),
            )
        if offset:
            stmt = stmt.offset(max(0, offset))
        if limit is not None:
            stmt = stmt.limit(max(0, limit))
        return list(self._db.scalars(stmt).all())

    def count_steps(self, execution_id: str) -> int:
        """Total persisted step rows for one execution (for pagination)."""
        return int(
            self._db.scalar(
                select(func.count(ExecutionStep.id)).where(
                    ExecutionStep.execution_id == execution_id
                )
            )
            or 0
        )

    def get_run_preview(self, execution_id: str) -> dict[str, dict[str, Any]]:
        """Compact last-step-per-node summary for canvas previews.

        The full trace can be multi-MB; workflow editor startup only needs
        per-node status/duration/counts/errors, which fit in a small map from
        the existing telemetry rows without transferring trace payloads.
        """
        ranked = (
            select(
                ExecutionStep.node_id.label("node_id"),
                ExecutionStep.status.label("status"),
                ExecutionStep.duration_ms.label("duration_ms"),
                ExecutionStep.input_record_count.label("input_count"),
                ExecutionStep.output_record_count.label("output_count"),
                ExecutionStep.error_code.label("error_code"),
                ExecutionStep.error_message.label("error_message"),
                ExecutionStep.error_details.label("error_details"),
                func.row_number()
                .over(
                    partition_by=ExecutionStep.node_id,
                    order_by=(
                        ExecutionStep.sequence_number.desc(),
                        ExecutionStep.id.desc(),
                    ),
                )
                .label("row_num"),
            )
            .where(ExecutionStep.execution_id == execution_id)
            .subquery()
        )
        rows = self._db.execute(
            select(
                ranked.c.node_id,
                ranked.c.status,
                ranked.c.duration_ms,
                ranked.c.input_count,
                ranked.c.output_count,
                ranked.c.error_code,
                ranked.c.error_message,
                ranked.c.error_details,
            ).where(ranked.c.row_num == 1)
        ).all()
        preview: dict[str, dict[str, Any]] = {}
        for row in rows:
            node_id = str(row.node_id) if row.node_id else ""
            if not node_id:
                continue
            details = row.error_details if isinstance(row.error_details, dict) else None
            note = details.get("note") if details else None
            error = None
            if row.error_message:
                error = str(row.error_message)
            elif details:
                raw_error = details.get("error") or details.get("message")
                if raw_error:
                    error = str(raw_error)
            elif row.error_code:
                error = str(row.error_code)
            preview[node_id] = {
                "status": row.status,
                "durationMs": row.duration_ms,
                "inputCount": int(row.input_count or 0),
                "outputCount": int(row.output_count or 0),
                "note": note,
                "error": error,
            }
        if preview:
            return preview
        return self._run_preview_from_trace(execution_id)

    def _run_preview_from_trace(self, execution_id: str) -> dict[str, dict[str, Any]]:
        """Last status/timing per node for pre-telemetry executions.

        Rows finalized before the ``execution_steps`` table existed only have
        the stored JSON trace. Project just the display fields server-side so
        the summary endpoint still paints canvas chips without loading trace
        payloads.
        """
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql":
            rows = self._db.execute(
                text(
                    """
                    WITH src AS (
                        SELECT CASE
                            WHEN trace IS NULL THEN '[]'::json
                            WHEN json_typeof(trace) = 'array' THEN trace
                            ELSE '[]'::json
                        END AS trace
                        FROM executions
                        WHERE id = :execution_id
                    )
                    SELECT DISTINCT ON (node_id)
                        node_id, status, duration_ms, note, error
                    FROM (
                        SELECT elem->>'node_id' AS node_id,
                               elem->>'status' AS status,
                               NULLIF(elem->>'duration_ms', '')::float
                                   AS duration_ms,
                               elem->>'note' AS note,
                               elem->'error' AS error,
                               ord
                        FROM src
                        CROSS JOIN LATERAL json_array_elements(src.trace)
                            WITH ORDINALITY AS t(elem, ord)
                        WHERE elem->>'node_id' IS NOT NULL
                    ) projected
                    ORDER BY node_id, ord DESC
                    """
                ),
                {"execution_id": execution_id},
            ).all()
            preview: dict[str, dict[str, Any]] = {}
            for row in rows:
                node_id = str(row.node_id or "")
                if not node_id:
                    continue
                error = row.error
                if isinstance(error, dict):
                    error = error.get("message") or error.get("code") or str(error)
                preview[node_id] = {
                    "status": row.status,
                    "durationMs": row.duration_ms,
                    "inputCount": 0,
                    "outputCount": 0,
                    "note": row.note,
                    "error": str(error) if error else None,
                }
            return preview

        trace = self.get_trace_value(execution_id) or []
        preview = {}
        for step in trace:
            if not isinstance(step, dict):
                continue
            node_id = str(step.get("node_id") or "")
            if not node_id:
                continue
            error = step.get("error")
            if isinstance(error, dict):
                error = error.get("message") or error.get("code") or str(error)
            preview[node_id] = {
                "status": step.get("status"),
                "durationMs": step.get("duration_ms"),
                "inputCount": 0,
                "outputCount": 0,
                "note": step.get("note"),
                "error": str(error) if error else None,
            }
        return preview

    def count_trace_rows(self, execution_id: str) -> int:
        """Count stored trace steps without transferring their payloads.

        The column is native JSON (not JSONB); using ``json_array_length``
        avoids the expensive full-column JSON->JSONB cast.
        """
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql":
            value = self._db.scalar(
                text(
                    """
                    SELECT CASE
                        WHEN executions.trace IS NULL THEN 0
                        WHEN json_typeof(executions.trace) = 'array'
                            THEN json_array_length(executions.trace)
                        ELSE 0
                    END
                    FROM executions
                    WHERE executions.id = :execution_id
                    """
                ),
                {"execution_id": execution_id},
            )
            return int(value or 0)
        trace = self.get_trace_value(execution_id) or []
        return len(trace)

    def get_trace_page(
        self,
        execution_id: str,
        *,
        offset: int = 0,
        limit: int | None = None,
        include_payloads: bool = True,
    ) -> list[dict[str, Any]]:
        """Return a bounded page of stored trace steps.

        Single-row payload lookups use PostgreSQL's native JSON integer index
        (``trace -> offset``). Bounded multi-row pages are projected with
        ``json_array_elements`` + ``json_agg`` so only the requested rows
        cross the wire; the full column is decoded in Python only for
        unbounded/all-row requests. Metadata-only requests strip the heavy
        input/output keys from just the requested rows.
        """
        start = max(0, offset)
        if limit is not None and limit <= 0:
            return []
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql" and limit == 1:
            step = self._db.scalar(
                text(
                    """
                    SELECT executions.trace -> :offset
                    FROM executions
                    WHERE executions.id = :execution_id
                    AND executions.trace IS NOT NULL
                    AND json_typeof(executions.trace) = 'array'
                    """
                ),
                {"execution_id": execution_id, "offset": start},
            )
            if isinstance(step, str):
                try:
                    step = json.loads(step)
                except ValueError:
                    step = None
            if not isinstance(step, dict):
                return []
            if not include_payloads:
                for key in ("inputs", "outputs", "full_inputs", "full_outputs"):
                    step = {k: v for k, v in step.items() if k != key}
            return [step]

        if dialect == "postgresql" and limit is not None:
            page = self._db.scalar(
                text(
                    """
                    WITH src AS (
                        SELECT CASE
                            WHEN trace IS NULL THEN '[]'::json
                            WHEN json_typeof(trace) = 'array' THEN trace
                            ELSE '[]'::json
                        END AS trace
                        FROM executions
                        WHERE id = :execution_id
                    )
                    SELECT COALESCE(
                        json_agg(elem ORDER BY ord),
                        '[]'::json
                    )
                    FROM src
                    CROSS JOIN LATERAL json_array_elements(src.trace)
                        WITH ORDINALITY AS t(elem, ord)
                    WHERE ord > :start AND ord <= :end
                    """
                ),
                {
                    "execution_id": execution_id,
                    "start": start,
                    "end": start + limit,
                },
            )
            if isinstance(page, str):
                try:
                    page = json.loads(page)
                except ValueError:
                    page = []
            sliced = [
                dict(step)
                for step in (page or [])
                if isinstance(step, dict)
            ]
            if not include_payloads:
                for step in sliced:
                    for key in ("inputs", "outputs", "full_inputs", "full_outputs"):
                        step.pop(key, None)
            return sliced

        trace = self.get_trace_value(execution_id) or []
        end = None if limit is None else start + max(0, limit)
        sliced = [
            dict(step)
            for step in trace[start:end]
            if isinstance(step, dict)
        ]
        if not include_payloads:
            for step in sliced:
                for key in ("inputs", "outputs", "full_inputs", "full_outputs"):
                    step.pop(key, None)
        return sliced

    def list_step_summaries(self, execution_id: str) -> list[Any]:
        """Payload-free step metadata rows for the timeline endpoint.

        ``ExecutionStep.inputs``/``outputs`` are multi-MB JSON documents on
        per-record runs; timeline events only need timing/count/error columns.
        """
        return list(
            self._db.execute(
                select(
                    ExecutionStep.id,
                    ExecutionStep.node_id,
                    ExecutionStep.node_type,
                    ExecutionStep.step_name,
                    ExecutionStep.status,
                    ExecutionStep.started_at,
                    ExecutionStep.completed_at,
                    ExecutionStep.duration_ms,
                    ExecutionStep.input_record_count,
                    ExecutionStep.output_record_count,
                    ExecutionStep.created_record_count,
                    ExecutionStep.updated_record_count,
                    ExecutionStep.skipped_record_count,
                    ExecutionStep.failed_record_count,
                    ExecutionStep.error_type,
                    ExecutionStep.error_code,
                    ExecutionStep.error_message,
                )
                .where(ExecutionStep.execution_id == execution_id)
                .order_by(ExecutionStep.sequence_number.asc())
            ).all()
        )

    def _api_requests_statement(
        self, execution_id: str
    ) -> Select[tuple[ApiRequestTelemetry]]:
        """Lightweight API-call rows (payload columns stay deferred)."""
        return (
            select(ApiRequestTelemetry)
            .options(
                defer(ApiRequestTelemetry.request_payload),
                defer(ApiRequestTelemetry.response_payload),
            )
            .where(ApiRequestTelemetry.execution_id == execution_id)
        )

    def list_api_requests(
        self,
        execution_id: str,
        *,
        page: int,
        page_size: int,
        focus_request_id: str | None = None,
    ) -> tuple[list[ApiRequestTelemetry], int, int]:
        """Return one lightweight page, the total, and the effective page.

        ``focus_request_id`` keeps the API inspector's deep-link semantics:
        when the referenced row exists, the returned page is the one that
        contains it, using the same ``created_at, id`` ordering as the list.
        """
        total = (
            self._db.scalar(
                select(func.count(ApiRequestTelemetry.id)).where(
                    ApiRequestTelemetry.execution_id == execution_id
                )
            )
            or 0
        )

        effective_page = page
        if focus_request_id:
            target = self.get_api_request(execution_id, focus_request_id)
            if target is not None:
                preceding = (
                    self._db.scalar(
                        select(func.count(ApiRequestTelemetry.id)).where(
                            ApiRequestTelemetry.execution_id == execution_id,
                            or_(
                                ApiRequestTelemetry.created_at < target.created_at,
                                and_(
                                    ApiRequestTelemetry.created_at
                                    == target.created_at,
                                    ApiRequestTelemetry.id < target.id,
                                ),
                            ),
                        )
                    )
                    or 0
                )
                effective_page = (preceding // page_size) + 1

        rows = self._db.scalars(
            self._api_requests_statement(execution_id)
            .order_by(
                ApiRequestTelemetry.created_at.asc(),
                ApiRequestTelemetry.id.asc(),
            )
            .offset((effective_page - 1) * page_size)
            .limit(page_size)
        ).all()
        return list(rows), int(total), effective_page

    def list_api_calls(self, execution_id: str) -> list[ApiRequestTelemetry]:
        """All API-call rows for the timeline, oldest first (payload-free)."""
        return list(
            self._db.scalars(
                self._api_requests_statement(execution_id).order_by(
                    ApiRequestTelemetry.created_at.asc()
                )
            ).all()
        )

    def list_api_call_summaries(self, execution_id: str) -> list[Any]:
        """Minimal API-call fields needed to decorate timeline step events."""
        return list(
            self._db.execute(
                select(
                    ApiRequestTelemetry.id,
                    ApiRequestTelemetry.step_id,
                    ApiRequestTelemetry.http_method,
                    ApiRequestTelemetry.endpoint_url,
                    ApiRequestTelemetry.http_status_code,
                    ApiRequestTelemetry.duration_ms,
                )
                .where(ApiRequestTelemetry.execution_id == execution_id)
                .order_by(
                    ApiRequestTelemetry.created_at.asc(),
                    ApiRequestTelemetry.id.asc(),
                )
            ).all()
        )

    def list_api_request_heads(
        self, execution_id: str, node_ids: Sequence[str], *, per_node: int = 10
    ) -> list[ApiRequestTelemetry]:
        """First ``per_node`` captured requests per node, payloads included.

        Windowed in SQL so a loop node with thousands of captured requests
        does not load every payload just to keep the newest/first ten.
        """
        if not node_ids:
            return []
        ranked = (
            select(
                ApiRequestTelemetry.id.label("request_id"),
                func.row_number()
                .over(
                    partition_by=ApiRequestTelemetry.node_id,
                    order_by=(
                        ApiRequestTelemetry.created_at.asc(),
                        ApiRequestTelemetry.id.asc(),
                    ),
                )
                .label("row_num"),
            )
            .where(
                ApiRequestTelemetry.execution_id == execution_id,
                ApiRequestTelemetry.node_id.in_(list(node_ids)),
            )
            .subquery()
        )
        return list(
            self._db.scalars(
                select(ApiRequestTelemetry)
                .join(ranked, ApiRequestTelemetry.id == ranked.c.request_id)
                .where(ranked.c.row_num <= per_node)
                .order_by(
                    ApiRequestTelemetry.node_id,
                    ApiRequestTelemetry.created_at.asc(),
                    ApiRequestTelemetry.id.asc(),
                )
            ).all()
        )

    def get_api_request(
        self, execution_id: str, request_id: str
    ) -> ApiRequestTelemetry | None:
        """Load the full request/response capture for one outbound call."""
        return self._db.scalar(
            select(ApiRequestTelemetry).where(
                ApiRequestTelemetry.execution_id == execution_id,
                ApiRequestTelemetry.id == request_id,
            )
        )

    def list_retries(self, execution_id: str) -> list[ExecutionRetryHistory]:
        """Retry attempts where the execution is either the original or retry."""
        return list(
            self._db.scalars(
                select(ExecutionRetryHistory)
                .where(
                    (ExecutionRetryHistory.original_execution_id == execution_id)
                    | (ExecutionRetryHistory.retry_execution_id == execution_id)
                )
                .order_by(ExecutionRetryHistory.attempt_number.asc())
            ).all()
        )

    def latest_for_workflow(self, workflow_id: str) -> Execution | None:
        """Most recent execution for a workflow (stable id tie-break)."""
        return self._db.scalar(
            select(Execution)
            .where(Execution.workflow_id == workflow_id)
            .order_by(Execution.started_at.desc(), Execution.id.desc())
            .limit(1)
        )

    def latest_with_results(
        self, workflow_id: str, *, limit: int = 5
    ) -> list[Execution]:
        """Newest executions that stored results, for upstream-context previews.

        JSON columns persist Python ``None`` as JSON ``null`` rather than SQL
        NULL on some dialects, so both spellings are excluded.
        """
        rows = [
            row
            for row in self._db.scalars(
                select(Execution)
                .where(
                    Execution.workflow_id == workflow_id,
                    Execution.results.is_not(None),
                )
                .order_by(Execution.started_at.desc())
                .limit(limit + 5)
            ).all()
            if row.results is not None
        ]
        return rows[:limit]

    def latest_output_first_items(self, workflow_id: str) -> dict[str, dict[str, list[Any]]]:
        """First output item per node/handle from the newest execution with results.

        Upstream-field discovery only needs the first item to infer field paths.
        Loading a complete ``results`` payload (often tens of MB) and casting it
        to text can exceed the database statement timeout, so PostgreSQL
        extracts the first item in-database.
        """
        dialect = self._db.bind.dialect.name if self._db.bind is not None else ""
        if dialect == "postgresql":
            rows = self._db.execute(
                text(
                    """
                    WITH latest AS (
                        SELECT results
                        FROM executions
                        WHERE workflow_id = :workflow_id
                          AND results IS NOT NULL
                        ORDER BY started_at DESC, id DESC
                        LIMIT 1
                    )
                    SELECT n.key AS node_id, h.key AS handle, h.value -> 0 AS first_item
                    FROM latest
                    CROSS JOIN LATERAL json_each(
                        COALESCE(results -> 'outputs', '{}'::json)
                    ) AS n
                    CROSS JOIN LATERAL json_each(
                        CASE WHEN json_typeof(n.value) = 'object'
                             THEN n.value ELSE '{}'::json END
                    ) AS h
                    WHERE h.value IS NOT NULL
                    """
                ),
                {"workflow_id": workflow_id},
            ).all()
            outputs: dict[str, dict[str, list[Any]]] = {}
            for node_id, handle, first_item in rows:
                if first_item is None:
                    continue
                outputs.setdefault(str(node_id), {})[str(handle)] = [first_item]
            return outputs

        # Non-PostgreSQL fallback (tests/local sqlite): only one row is loaded.
        rows = self.latest_with_results(workflow_id, limit=1)
        if not rows or not isinstance(rows[0].results, dict):
            return {}
        outputs = {}
        for node_id, handles in (rows[0].results.get("outputs") or {}).items():
            if not isinstance(handles, dict):
                continue
            for handle, items in handles.items():
                if isinstance(items, list) and items:
                    outputs.setdefault(str(node_id), {})[str(handle)] = [items[0]]
        return outputs

    def list_page(
        self,
        workflow_ids: Iterable[str] | SelectBase,
        *,
        filters: ExecutionFilters | None = None,
        sort_by: str = "started_at",
        sort_dir: str = "desc",
        page: int = 1,
        page_size: int = 50,
    ) -> tuple[list[Execution], int]:
        """Return one page plus the unpaginated total for the same filters."""
        if isinstance(workflow_ids, SelectBase):
            source: Sequence[str] | SelectBase = workflow_ids
        else:
            seq = list(workflow_ids)
            if not seq:
                return [], 0
            source = seq

        active_filters = filters or ExecutionFilters()
        stmt = self._filtered_statement(source, active_filters)

        total = self._db.scalar(
            select(func.count()).select_from(stmt.subquery())
        ) or 0

        col = SORT_COLUMNS.get(sort_by, Execution.started_at)
        order_clause = col.asc() if sort_dir.lower() == "asc" else col.desc()
        page_stmt = (
            stmt.order_by(order_clause, Execution.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
        return list(self._db.scalars(page_stmt).all()), int(total)

    def list_for_export(
        self,
        workflow_ids: Iterable[str] | SelectBase,
        *,
        filters: ExecutionFilters | None = None,
        limit: int,
    ) -> list[Execution]:
        """Newest matching rows for CSV export, without the count query."""
        if isinstance(workflow_ids, SelectBase):
            source: Sequence[str] | SelectBase = workflow_ids
        else:
            seq = list(workflow_ids)
            if not seq:
                return []
            source = seq

        active_filters = filters or ExecutionFilters()
        stmt = self._filtered_statement(source, active_filters)
        return list(
            self._db.scalars(
                stmt.order_by(Execution.started_at.desc(), Execution.id.desc())
                .limit(limit)
            ).all()
        )

    def _filtered_statement(
        self,
        workflow_ids: Sequence[str] | SelectBase,
        filters: ExecutionFilters,
    ) -> Select[tuple[Execution]]:
        stmt = self._apply_filters(self._base_statement(workflow_ids), filters)
        return self._apply_search(stmt, workflow_ids, filters)

    def _base_statement(
        self, workflow_ids: Sequence[str] | SelectBase
    ) -> Select[tuple[Execution]]:
        """Execution rows scoped to accessible workflows, without heavy JSON."""
        return (
            select(Execution)
            .options(
                defer(Execution.trace),
                defer(Execution.results),
                defer(Execution.results_preview),
                defer(Execution.workflow_data),
                defer(Execution.node_statuses),
            )
            .where(Execution.workflow_id.in_(workflow_ids))
        )

    def _apply_filters(
        self,
        stmt: Select[tuple[Execution]],
        filters: ExecutionFilters,
    ) -> Select[tuple[Execution]]:
        if filters.workflow_id:
            stmt = stmt.where(Execution.workflow_id == filters.workflow_id)
        if filters.status:
            st_lower = filters.status.lower()
            status_group = STATUS_FILTER_GROUPS.get(st_lower)
            if status_group is not None:
                stmt = stmt.where(Execution.status.in_(status_group))
            elif st_lower in ("partial_success", "retrying", "success"):
                stmt = stmt.where(Execution.status == st_lower)
            else:
                stmt = stmt.where(Execution.status == filters.status)
        if filters.connector:
            conn_term = filters.connector.strip()
            stmt = stmt.where(
                (Execution.source_connector.icontains(conn_term, autoescape=True))
                | (Execution.destination_connector.icontains(conn_term, autoescape=True))
            )
        if filters.source_object:
            stmt = stmt.where(
                Execution.source_object.icontains(
                    filters.source_object.strip(), autoescape=True
                )
            )
        if filters.destination_object:
            stmt = stmt.where(
                Execution.destination_object.icontains(
                    filters.destination_object.strip(), autoescape=True
                )
            )
        if filters.http_status is not None:
            stmt = stmt.where(Execution.http_status_code == filters.http_status)
        if filters.error_type:
            stmt = stmt.where(Execution.error_type == filters.error_type)
        if filters.trigger:
            stmt = stmt.where(Execution.trigger == filters.trigger)
        if not filters.include_children and filters.trigger != "sub_workflow":
            # Child executions are checkpoints for a parent run, not
            # independently resumable runs; hide them from the default list.
            stmt = stmt.where(Execution.trigger != "sub_workflow")
        if filters.started_after is not None:
            stmt = stmt.where(Execution.started_at >= filters.started_after)
        if filters.started_before is not None:
            stmt = stmt.where(Execution.started_at <= filters.started_before)
        return stmt

    def _apply_search(
        self,
        stmt: Select[tuple[Execution]],
        workflow_ids: Sequence[str] | SelectBase,
        filters: ExecutionFilters,
    ) -> Select[tuple[Execution]]:
        if not (filters.search and filters.search.strip()):
            return stmt

        if isinstance(workflow_ids, SelectBase):
            wf_id_list: Sequence[str] = list(
                self._db.scalars(_typing_cast(Executable, workflow_ids)).all()
            )
        else:
            wf_id_list = workflow_ids
        term = filters.search.strip()
        parsed_dt = parse_datetime_query(term)
        date_win = parsed_dt.get("window") if parsed_dt else None
        dt_start, dt_end = date_win if date_win else (None, None)

        matching_wf_ids = self._matching_workflow_ids(wf_id_list, term)
        matching_user_ids = self._matching_user_ids(wf_id_list, term)
        matching_step_exec_ids = self._matching_step_execution_ids(
            wf_id_list, term, dt_start, dt_end
        )
        matching_req_exec_ids = self._matching_api_execution_ids(
            wf_id_list, term, dt_start, dt_end
        )
        matching_staged_exec_ids = self._matching_staged_execution_ids(
            wf_id_list, term, dt_start, dt_end
        )
        matching_err_exec_ids = self._matching_error_execution_ids(
            wf_id_list, term, dt_start, dt_end
        )

        predicates: list[Any] = [
            Execution.id.icontains(term, autoescape=True),
            Execution.source_connector.icontains(term, autoescape=True),
            Execution.destination_connector.icontains(term, autoescape=True),
            Execution.source_object.icontains(term, autoescape=True),
            Execution.destination_object.icontains(term, autoescape=True),
            Execution.trigger.icontains(term, autoescape=True),
            Execution.status.icontains(term, autoescape=True),
            Execution.api_endpoint.icontains(term, autoescape=True),
            Execution.http_method.icontains(term, autoescape=True),
            Execution.error_summary.icontains(term, autoescape=True),
            Execution.error_code.icontains(term, autoescape=True),
            Execution.error_type.icontains(term, autoescape=True),
            Execution.correlation_id.icontains(term, autoescape=True),
            Execution.parent_execution_id.icontains(term, autoescape=True),
            Execution.search_text.icontains(term, autoescape=True),
            cast(Execution.error, String).icontains(term, autoescape=True),
            cast(Execution.trigger_data, String).icontains(term, autoescape=True),
            cast(Execution.results, String).icontains(term, autoescape=True),
            cast(Execution.trace, String).icontains(term, autoescape=True),
            cast(Execution.workflow_data, String).icontains(term, autoescape=True),
        ]

        if dt_start and dt_end:
            predicates.append(Execution.started_at.between(dt_start, dt_end))
            predicates.append(Execution.finished_at.between(dt_start, dt_end))

        if term.isdigit() and len(term) == 3:
            try:
                predicates.append(Execution.http_status_code == int(term))
            except Exception:
                pass

        # Individual words support for multi-word search queries
        words = [w.strip() for w in term.split() if len(w.strip()) >= 2]
        if len(words) > 1:
            for word in words[:4]:
                predicates.append(Execution.search_text.icontains(word, autoescape=True))
                predicates.append(Execution.id.icontains(word, autoescape=True))
                predicates.append(Execution.status.icontains(word, autoescape=True))
                predicates.append(Execution.source_connector.icontains(word, autoescape=True))
                predicates.append(Execution.destination_connector.icontains(word, autoescape=True))
                predicates.append(Execution.error_summary.icontains(word, autoescape=True))

        if matching_wf_ids:
            predicates.append(Execution.workflow_id.in_(matching_wf_ids))
        if matching_user_ids:
            predicates.append(Execution.user_id.in_(matching_user_ids))
        if matching_step_exec_ids:
            predicates.append(Execution.id.in_(matching_step_exec_ids))
        if matching_req_exec_ids:
            predicates.append(Execution.id.in_(matching_req_exec_ids))
        if matching_staged_exec_ids:
            predicates.append(Execution.id.in_(matching_staged_exec_ids))
        if matching_err_exec_ids:
            predicates.append(Execution.id.in_(matching_err_exec_ids))

        return stmt.where(or_(*predicates))

    def _matching_workflow_ids(
        self, workflow_ids: Sequence[str], term: str
    ) -> list[str]:
        return [
            wid
            for (wid,) in self._db.execute(
                select(WorkflowRecord.id).where(
                    WorkflowRecord.id.in_(workflow_ids),
                    or_(
                        WorkflowRecord.name.icontains(term, autoescape=True),
                        WorkflowRecord.description.icontains(term, autoescape=True),
                    ),
                )
            ).all()
        ]

    def _matching_user_ids(
        self, workflow_ids: Sequence[str], term: str
    ) -> list[int]:
        return [
            uid
            for (uid,) in self._db.execute(
                select(User.id).where(
                    User.id.in_(
                        select(Execution.user_id).where(
                            Execution.workflow_id.in_(workflow_ids)
                        )
                    ),
                    User.email.icontains(term, autoescape=True),
                )
            ).all()
        ]

    def _matching_step_execution_ids(
        self,
        workflow_ids: Sequence[str],
        term: str,
        dt_start: datetime | None,
        dt_end: datetime | None,
    ) -> list[str]:
        step_preds = [
            ExecutionStep.step_name.icontains(term, autoescape=True),
            ExecutionStep.node_id.icontains(term, autoescape=True),
            ExecutionStep.node_type.icontains(term, autoescape=True),
            ExecutionStep.error_message.icontains(term, autoescape=True),
            cast(ExecutionStep.inputs, String).icontains(term, autoescape=True),
            cast(ExecutionStep.outputs, String).icontains(term, autoescape=True),
        ]
        if dt_start and dt_end:
            step_preds.append(ExecutionStep.started_at.between(dt_start, dt_end))
            step_preds.append(ExecutionStep.completed_at.between(dt_start, dt_end))

        return [
            eid
            for (eid,) in self._db.execute(
                select(ExecutionStep.execution_id)
                .join(Execution, ExecutionStep.execution_id == Execution.id)
                .where(
                    Execution.workflow_id.in_(workflow_ids),
                    or_(*step_preds),
                )
                .distinct()
                .limit(500)
            ).all()
        ]

    def _matching_api_execution_ids(
        self,
        workflow_ids: Sequence[str],
        term: str,
        dt_start: datetime | None,
        dt_end: datetime | None,
    ) -> list[str]:
        api_preds = [
            ApiRequestTelemetry.endpoint_url.icontains(term, autoescape=True),
            ApiRequestTelemetry.connector_name.icontains(term, autoescape=True),
            ApiRequestTelemetry.http_method.icontains(term, autoescape=True),
            ApiRequestTelemetry.error_message.icontains(term, autoescape=True),
            cast(ApiRequestTelemetry.request_payload, String).icontains(term, autoescape=True),
            cast(ApiRequestTelemetry.response_payload, String).icontains(term, autoescape=True),
            cast(ApiRequestTelemetry.request_headers, String).icontains(term, autoescape=True),
            cast(ApiRequestTelemetry.query_params, String).icontains(term, autoescape=True),
        ]
        if dt_start and dt_end:
            api_preds.append(
                ApiRequestTelemetry.created_at.between(dt_start, dt_end)
            )

        return [
            eid
            for (eid,) in self._db.execute(
                select(ApiRequestTelemetry.execution_id)
                .join(Execution, ApiRequestTelemetry.execution_id == Execution.id)
                .where(
                    Execution.workflow_id.in_(workflow_ids),
                    or_(*api_preds),
                )
                .distinct()
                .limit(500)
            ).all()
        ]

    def _matching_staged_execution_ids(
        self,
        workflow_ids: Sequence[str],
        term: str,
        dt_start: datetime | None,
        dt_end: datetime | None,
    ) -> list[str]:
        try:
            from app.models.staged_record import StagedContactRecord

            staged_preds = [
                StagedContactRecord.first_name.icontains(term, autoescape=True),
                StagedContactRecord.last_name.icontains(term, autoescape=True),
                StagedContactRecord.email.icontains(term, autoescape=True),
                StagedContactRecord.phone.icontains(term, autoescape=True),
                StagedContactRecord.department.icontains(term, autoescape=True),
                StagedContactRecord.title.icontains(term, autoescape=True),
                StagedContactRecord.status.icontains(term, autoescape=True),
                StagedContactRecord.mailing_street.icontains(term, autoescape=True),
                StagedContactRecord.mailing_city.icontains(term, autoescape=True),
                StagedContactRecord.mailing_state.icontains(term, autoescape=True),
                StagedContactRecord.mailing_postal_code.icontains(term, autoescape=True),
                StagedContactRecord.mailing_country.icontains(term, autoescape=True),
                StagedContactRecord.description.icontains(term, autoescape=True),
                StagedContactRecord.error_message.icontains(term, autoescape=True),
                StagedContactRecord.salesforce_id.icontains(term, autoescape=True),
                cast(StagedContactRecord.raw_data, String).icontains(term, autoescape=True),
            ]
            if dt_start and dt_end:
                staged_preds.append(
                    StagedContactRecord.created_at.between(dt_start, dt_end)
                )

            return [
                eid
                for (eid,) in self._db.execute(
                    select(StagedContactRecord.execution_id)
                    .join(
                        Execution,
                        StagedContactRecord.execution_id == Execution.id,
                    )
                    .where(
                        Execution.workflow_id.in_(workflow_ids),
                        or_(*staged_preds),
                    )
                    .distinct()
                    .limit(500)
                ).all()
            ]
        except Exception:
            logger.warning(
                "staged-record search subquery failed term=%r", term, exc_info=True
            )
            return []

    def _matching_error_execution_ids(
        self,
        workflow_ids: Sequence[str],
        term: str,
        dt_start: datetime | None,
        dt_end: datetime | None,
    ) -> list[str]:
        try:
            from app.models.error_event import ErrorEvent

            err_preds = [
                ErrorEvent.message.icontains(term, autoescape=True),
                ErrorEvent.title.icontains(term, autoescape=True),
                ErrorEvent.code.icontains(term, autoescape=True),
                ErrorEvent.category.icontains(term, autoescape=True),
                ErrorEvent.resolution.icontains(term, autoescape=True),
            ]
            if dt_start and dt_end:
                err_preds.append(ErrorEvent.created_at.between(dt_start, dt_end))

            return [
                eid
                for (eid,) in self._db.execute(
                    select(ErrorEvent.execution_id)
                    .join(Execution, ErrorEvent.execution_id == Execution.id)
                    .where(
                        Execution.workflow_id.in_(workflow_ids),
                        ErrorEvent.execution_id.isnot(None),
                        or_(*err_preds),
                    )
                    .distinct()
                    .limit(500)
                ).all()
            ]
        except Exception:
            logger.warning(
                "error-event search subquery failed term=%r", term, exc_info=True
            )
            return []
