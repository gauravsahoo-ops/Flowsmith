"""Execution endpoints (spec 9): run, list, detail, items, retry, cancel.

Runs flow through the job queue (Phase 15, spec 13): the API creates the
execution row in ``queued`` state and enqueues a job; a worker (the
embedded consumer by default, or external ``python -m app.queue.worker``
processes) claims it, transitions it to ``running``, executes and
persists the outcome (spec 25). Cancellation is cooperative and durable:
the endpoint marks the execution ``cancelling`` and the worker's monitor
picks it up (spec 36).
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import cast, func, or_, select, String
from sqlalchemy.orm import Session

from app.api.access import (
    accessible_ids,
    accessible_ids_select,
    batch_permissions,
    get_permission,
    get_workflow,
    validate_connector_ownership,
)
from app.api.auth import get_current_user
from app.api.common import ok, page_params
from app.audit import (
    EXECUTION_EXPORT,
    EXECUTION_RUN,
    log_event,
)
from app.db import get_db
from app.engine.errors import WorkflowValidationError
from app.engine.redact import (
    preview_sanitize,
    preview_with_budget,
    redact_results,
    redact_sensitive,
    redact_trace_steps,
    sanitize_csv_cell,
)
from app.models import Execution, User
from app.models.monitoring_telemetry import (
    ApiRequestTelemetry,
    ExecutionStep,
)
from app.models.workflow import WorkflowRecord
from app.orchestration.checkpoint import ancestor_ids
from app.queue.worker import ensure_embedded_consumer
from app.repositories import ExecutionFilters, ExecutionRepository
from app.services.execution_payloads import (
    get_node_output_meta,
    get_node_output_page,
    iter_chunk_payloads,
    load_node_output,
    store_node_output,
)
from app.services.execution_service import ExecutionService, ExecutionServiceError

router = APIRouter(tags=["executions"])
logger = logging.getLogger("api.executions")

IN_PROGRESS_STATUSES = frozenset({"queued", "running", "cancelling"})
EXPORT_ROW_LIMIT = 10_000
# Trace rows are already bounded by the executor (one row per record step),
# and per-record steps keep their single input item. Each nested list inside
# a row must stay small too: the same 200-300 record array is attached to the
# loop/trigger/IF steps, so a 500-item window multiplied the detail payload to
# ~12 MB for a 291-step run and locked the inspector UI while it rendered.
# 10 mirrors the results preview (MAX_PREVIEW_ITEMS); the full data remains
# available through the execution export.
TRACE_PREVIEW_MAX_ITEMS = 10
TRACE_PREVIEW_MAX_ROWS = 5000
TRACE_PAGE_MAX_LIMIT = 500
TRACE_DEFAULT_PAGE_LIMIT = 200


def _trace_pagination(
    *, total: int, offset: int, returned: int, limit: int | None
) -> dict[str, Any]:
    next_offset = offset + returned
    has_more = next_offset < total
    return {
        "total": total,
        "offset": offset,
        "limit": limit,
        "has_more": has_more,
        "next_offset": next_offset if has_more else None,
    }


def _fill_trace_payloads_from_results(
    repo: ExecutionRepository,
    execution_id: str,
    trace: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Backfill legacy trace rows whose stored inputs/outputs were omitted.

    Skipped rows intentionally carry no payload, so they must not trigger a
    full results-column read. Modern traces have complete payloads and skip
    this path entirely.
    """
    if not any(
        isinstance(step, dict)
        and str(step.get("status") or "").lower() != "skipped"
        and (not step.get("outputs") or not step.get("inputs"))
        for step in trace
    ):
        return trace
    results = repo.get_results_value(execution_id)
    if not isinstance(results, dict):
        return trace
    results_outputs = results.get("outputs")
    results_inputs = results.get("inputs")
    for step in trace:
        nid = step.get("node_id")
        if (
            not step.get("outputs")
            and isinstance(results_outputs, dict)
            and nid in results_outputs
        ):
            step["outputs"] = results_outputs[nid]
        if (
            not step.get("inputs")
            and isinstance(results_inputs, dict)
            and nid in results_inputs
        ):
            step["inputs"] = results_inputs[nid]
    return trace


def _preview_trace_rows(trace: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Window each trace step's payload without dropping record-level rows.

    The generic preview sanitizer caps a list at 50 entries. Applied to the
    trace itself that silently hid every record after the 50th even though
    the engine emitted per-record steps. Keep all rows, bound each row's
    inputs/outputs instead. A generous overall row cap protects the response
    from pathological multi-node runs; the omission is explicit and the full
    trace remains available through Export.
    """
    rows = [
        preview_sanitize(dict(step), max_items=TRACE_PREVIEW_MAX_ITEMS)
        for step in (trace or [])
        if isinstance(step, dict)
    ]
    if len(rows) > TRACE_PREVIEW_MAX_ROWS:
        omitted = len(rows) - TRACE_PREVIEW_MAX_ROWS
        rows = rows[:TRACE_PREVIEW_MAX_ROWS]
        rows.append({
            "node_id": "__trace_truncated__",
            "node_type": "trace",
            "status": "skipped",
            "started_at": rows[-1].get("started_at") if rows else None,
            "duration_ms": 0,
            "note": (
                f"Trace preview limited to {TRACE_PREVIEW_MAX_ROWS} rows; "
                f"{omitted} further steps are stored. Use Export for the complete trace."
            ),
        })
    return rows


class RunRequest(BaseModel):
    data: dict[str, Any] | list[dict[str, Any]] | None = None


class RetryRequest(BaseModel):
    """Retry the whole execution (default) or safely re-run from one failed node."""

    node_id: str | None = None
    reason: str | None = None
    idempotency_key: str | None = None


class ResumeRequest(BaseModel):
    """Approve/reject decision for a paused execution (Phase 32)."""

    approved: bool = True


def _public_pause_state(pause: Any) -> Any:
    """Return pause metadata without encrypted resume blobs.

    Tool-approval pauses carry an encrypted ReAct checkpoint in ``state``.
    The worker reads it from PostgreSQL; API clients only need the display
    metadata (tool, risk, message, approvers).
    """
    if not isinstance(pause, dict):
        return pause
    return {key: value for key, value in pause.items() if key != "state"}


def _to_dict(
    rec: Execution,
    wf_name: str | None = None,
    search: str | None = None,
    user_email: str | None = None,
    db: Session | None = None,
    preloaded_staged: list[Any] | None = None,
    preloaded_api_reqs: list[Any] | None = None,
    preloaded_errors: list[Any] | None = None,
    redact_search_values: bool = False,
) -> dict[str, Any]:
    duration_ms = rec.duration_ms
    if duration_ms is None and rec.started_at is not None:
        # SQLite returns naive datetimes while PostgreSQL returns aware ones.
        # Normalize both so acceptance runs on SQLite do not crash here.
        started = rec.started_at
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        finished = rec.finished_at or datetime.now(UTC)
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=UTC)
        duration_ms = round((finished - started).total_seconds() * 1000.0, 2)

    source_conn = rec.source_connector
    dest_conn = rec.destination_connector
    src_obj = rec.source_object
    dst_obj = rec.destination_object
    http_m = rec.http_method
    api_ep = rec.api_endpoint
    http_sc = rec.http_status_code
    r_read = rec.records_read or 0
    r_created = rec.records_created or 0
    r_updated = rec.records_updated or 0
    r_skipped = rec.records_skipped or 0
    r_failed = rec.records_failed or 0
    r_proc = rec.records_processed or 0
    if not wf_name:
        wf_name = getattr(rec, "workflow_name", None)

    # Dynamic fallback if integration metadata or status code is missing/default
    # CRITICAL PERFORMANCE GUARD: Avoid triggering lazy loading on deferred columns (trace, workflow_data)
    from sqlalchemy.orm.base import NO_VALUE

    raw_wf_data = rec.__dict__.get("workflow_data")
    wf_data = raw_wf_data if (raw_wf_data is not None and raw_wf_data is not NO_VALUE) else None

    raw_trace = rec.__dict__.get("trace")
    trace = raw_trace if (raw_trace is not None and raw_trace is not NO_VALUE) else None

    if wf_data is not None and (
        not dest_conn
        or dest_conn in ("flowsmith_output", "flowsmith.data_load", "data_load")
        or not src_obj
        or src_obj in ("payload", "trigger", "event", "data")
        or not dst_obj
        or not http_sc
        or r_read <= 1
    ):
        try:
            from app.services.telemetry_service import extract_execution_flow_metadata, extract_node_record_counts
            meta = extract_execution_flow_metadata(
                wf_data,
                trigger=rec.trigger,
                trace=trace,
                error=rec.error,
                status=rec.status,
                workflow_name=wf_name,
            )
            if dest_conn in ("flowsmith.data_load", "data_load", "csv_parser", "csv", "tsv", "file"):
                source_conn = "data_load"
                dest_conn = meta.get("destination_connector") or "flowsmith_output"
            elif not dest_conn or (dest_conn == "flowsmith_output" and meta.get("destination_connector") != "flowsmith_output"):
                dest_conn = meta.get("destination_connector") or dest_conn

            if not source_conn or (source_conn in ("manual", "schedule", "cron", "flowsmith_trigger") and meta.get("source_connector") == "data_load"):
                source_conn = meta.get("source_connector") or source_conn

            if not src_obj or src_obj in ("payload", "trigger", "event", "data"):
                src_obj = meta.get("source_object") or dst_obj or meta.get("destination_object")
            if not dst_obj:
                dst_obj = meta.get("destination_object") or src_obj
            if not http_m:
                http_m = meta.get("http_method")
            if not api_ep:
                api_ep = meta.get("api_endpoint")
            if not http_sc:
                http_sc = meta.get("http_status_code")

            if trace and (r_read <= 1 or r_proc <= 3):
                max_batch = 0
                ds_read = 0
                for s in trace:
                    c = extract_node_record_counts(s)
                    nt = str(s.get("node_type") or "").lower()
                    if "data_load" in nt or "csv" in nt:
                        ds_read = max(ds_read, c["output_record_count"], c["input_record_count"])
                    max_batch = max(max_batch, c["output_record_count"], c["input_record_count"])
                if max_batch > 1:
                    r_read = ds_read if ds_read > 0 else max_batch
                    r_proc = max_batch
                    r_created = max_batch
        except Exception:
            logger.debug("flow metadata extraction failed for execution=%s", rec.id, exc_info=True)
    elif wf_data is None:
        # Fallback defaults for list queries when snapshot is deferred
        if not source_conn:
            source_conn = rec.trigger or "manual"
        if not dest_conn or dest_conn in ("flowsmith_output", "flowsmith.data_load", "data_load"):
            dest_conn = dest_conn or "flowsmith_output"
        if not src_obj or src_obj in ("payload", "trigger", "event", "data"):
            src_obj = src_obj or "record"
        if not dst_obj:
            dst_obj = src_obj or "record"
        if not http_m:
            http_m = "POST"
        if not http_sc:
            http_sc = 200 if rec.status == "success" else (500 if rec.status in ("failed", "error", "timeout") else 202)

    search_matches = []
    if search and search.strip():
        try:
            from app.services.telemetry_service import extract_execution_search_matches
            search_matches = extract_execution_search_matches(
                rec,
                search.strip(),
                workflow_name=wf_name,
                user_email=user_email,
                db=db if (preloaded_staged is None and preloaded_api_reqs is None and preloaded_errors is None) else None,
                preloaded_staged=preloaded_staged,
                preloaded_api_reqs=preloaded_api_reqs,
                preloaded_errors=preloaded_errors,
                redact_values=redact_search_values,
            )
        except Exception:
            logger.warning(
                "search match extraction failed for execution=%s", rec.id, exc_info=True
            )

    return {
        "id": rec.id,
        "workflow_id": rec.workflow_id,
        "workflow_name": wf_name,
        "workflow_version": rec.workflow_version,
        "trigger": rec.trigger,
        "status": rec.status,
        "error": rec.error,
        "started_at": rec.started_at,
        "finished_at": rec.finished_at,
        "pause_state": _public_pause_state(rec.pause_state),
        "duration_ms": duration_ms,
        "queue_wait_ms": getattr(rec, "queue_wait_ms", None),
        "source_connector": source_conn or rec.trigger or "flowsmith_trigger",
        "destination_connector": dest_conn or "flowsmith_output",
        "source_object": src_obj,
        "destination_object": dst_obj,
        "http_method": http_m,
        "api_endpoint": api_ep,
        "http_status_code": http_sc,
        "records_read": r_read,
        "records_created": r_created,
        "records_updated": r_updated,
        "records_skipped": r_skipped,
        "records_failed": r_failed,
        "records_processed": r_proc if r_proc > 0 else (r_created + r_updated),
        "retry_count": rec.retry_count or 0,
        "error_type": rec.error_type,
        "error_code": rec.error_code,
        "error_summary": rec.error_summary or (rec.error.get("message") if isinstance(rec.error, dict) else str(rec.error) if rec.error else None),
        "correlation_id": rec.correlation_id,
        "parent_execution_id": rec.parent_execution_id,
        "organization_id": rec.organization_id,
        "workspace_id": rec.workspace_id,
        "search_matches": search_matches,
        "matched": bool(search_matches),
    }


def start_execution(
    db: Session,
    *,
    workflow_id: str,
    user_id: int,
    version: int,
    workflow_data: dict,
    trigger: str,
    trigger_items: list[dict[str, Any]],
    workspace_id: str | None = None,
    extra_payload: dict[str, Any] | None = None,
    parent_execution_id: str | None = None,
    retry_count: int = 0,
    correlation_id: str | None = None,
    organization_id: str | None = None,
) -> str:
    """Create the execution row (queued) and enqueue the job (spec 25/13).

    Shared by manual runs, webhooks, retries and the scheduler; returns the
    new execution id. This wrapper keeps the historical import/patch target
    (``app.api.executions.start_execution``) stable while the application
    service owns validation, row creation, enqueue/compensation, metrics and
    embedded-consumer startup.
    """
    nodes = workflow_data.get("nodes") if isinstance(workflow_data, dict) else None
    validate_connector_ownership(db, user_id, nodes)
    return ExecutionService(
        db,
        # Resolved at call time so tests can keep patching this module-level
        # symbol to suppress the embedded consumer.
        ensure_consumer=ensure_embedded_consumer,
    ).start_execution(
        workflow_id=workflow_id,
        user_id=user_id,
        version=version,
        workflow_data=workflow_data,
        trigger=trigger,
        trigger_items=trigger_items,
        workspace_id=workspace_id,
        extra_payload=extra_payload,
        parent_execution_id=parent_execution_id,
        retry_count=retry_count,
        correlation_id=correlation_id,
        organization_id=organization_id,
    )


def has_running_execution(db: Session, workflow_id: str) -> bool:
    """Spec 8.4/13: never run two executions of the same workflow at once
    for webhook/schedule triggers (skip if one is queued or running)."""
    return db.scalar(
        select(Execution.id).where(
            Execution.workflow_id == workflow_id,
            Execution.trigger != "sub_workflow",
            Execution.status.in_(
                ("queued", "running", "cancelling", "waiting_approval", "waiting_auth")
            ),
        )
    ) is not None


def workflow_workspace(db: Session, workflow_id: str) -> str | None:
    """Best-effort workspace lookup for env resolution (Phase 31).

    Executions carry their own snapshot and outlive workflow deletion;
    a missing row just means no workspace-scoped env vars.
    """
    from app.models.workflow import WorkflowRecord

    rec = db.get(WorkflowRecord, workflow_id)
    return rec.workspace_id if rec is not None else None


@router.post("/api/workflows/{workflow_id}/run", tags=["workflows"], status_code=status.HTTP_202_ACCEPTED)
def run_workflow(
    workflow_id: str,
    body: RunRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    raw = body.data if body is not None else None
    trigger_items: list[dict[str, Any]]
    if isinstance(raw, dict):
        trigger_items = [raw]
    else:
        trigger_items = raw if raw is not None else [{}]
    try:
        execution_id = start_execution(
            db,
            workflow_id=workflow_id,
            user_id=user.id,
            version=rec.version,
            workflow_data=rec.data,
            trigger="manual",
            trigger_items=trigger_items,
            workspace_id=rec.workspace_id,
            # Inactive workflows are previews: process only the first item
            # from the first node's array. Active workflows run the full data.
            extra_payload={"_single_item": not rec.active},
        )
    except WorkflowValidationError as ve:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=ve.to_dict())
    log_event(db, EXECUTION_RUN, target_type="workflow", target_id=workflow_id, user_id=user.id,
              detail={"execution_id": execution_id})
    return ok({"execution_id": execution_id})


def _can_view_execution(db: Session, rec: Execution, user: User) -> bool:
    """Owners and anyone who can view the workflow see its executions.

    After a workflow is (soft-)deleted, the owner may still inspect past
    executions: the rows carry their own snapshot and must remain
    auditable. Non-owners lose access with the workflow.
    """
    permission = get_permission(db, rec.workflow_id, user)
    if permission is not None:
        return True
    return rec.user_id == user.id


def _can_edit_execution(db: Session, rec: Execution, user: User) -> bool:
    permission = get_permission(db, rec.workflow_id, user)
    return permission in ("owner", "edit")


def _parse_iso_timestamp(value: str | None, field: str) -> datetime | None:
    """Parse an ISO-8601 query timestamp; keep the historical 422 shape."""
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError) as exc:
        raise HTTPException(
            422,
            f"{field} must be a valid ISO-8601 timestamp.",
        ) from exc


def _execution_filters(
    *,
    workflow_id: str | None,
    status: str | None,
    connector: str | None,
    source_object: str | None,
    destination_object: str | None,
    http_status: int | None,
    error_type: str | None,
    trigger: str | None,
    search: str | None,
    start_date: str | None,
    end_date: str | None,
    include_children: bool = False,
) -> ExecutionFilters:
    return ExecutionFilters(
        workflow_id=workflow_id,
        status=status,
        connector=connector,
        source_object=source_object,
        destination_object=destination_object,
        http_status=http_status,
        error_type=error_type,
        trigger=trigger,
        search=search,
        include_children=include_children,
        started_after=_parse_iso_timestamp(start_date, "start_date"),
        started_before=_parse_iso_timestamp(end_date, "end_date"),
    )


@router.get("/api/executions/universal-search")
def universal_search_executions_endpoint(
    q: str,
    category: str = "all",
    workflow_id: str | None = None,
    status: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    page: int = 1,
    pageSize: int = 20,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """YouTube-like Universal Search across all execution logs, steps, errors, and telemetry."""
    from app.services.telemetry_service import search_universal_executions

    res = search_universal_executions(
        db,
        user,
        query=q,
        category=category,
        workflow_id=workflow_id,
        status=status,
        start_date=start_date,
        end_date=end_date,
        page=page,
        page_size=pageSize,
    )
    return ok(res["results"], {
        "page": res["page"],
        "pageSize": res["pageSize"],
        "total": res["total"],
        "query": res["query"],
        "category": res["category"],
        "facets": res["facets"],
    })


@router.get("/api/executions")
def list_executions(
    workflow_id: str | None = None,
    status: str | None = None,
    connector: str | None = None,
    source_object: str | None = None,
    destination_object: str | None = None,
    http_status: int | None = None,
    error_type: str | None = None,
    trigger: str | None = None,
    search: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    include_children: bool = False,
    sort_by: str = "started_at",
    sort_dir: str = "desc",
    page: int = 1,
    pageSize: int = 50,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    page, size = page_params(page=page, pageSize=pageSize)
    # Search still needs the id set for its multi-table matching; plain
    # listing scopes SQL directly to the access subquery.
    ids = (
        accessible_ids(db, user)
        if search and search.strip()
        else accessible_ids_select(db, user)
    )
    if isinstance(ids, set) and not ids:
        return ok([], {"page": page, "pageSize": size, "total": 0})

    filters = _execution_filters(
        workflow_id=workflow_id,
        status=status,
        connector=connector,
        source_object=source_object,
        destination_object=destination_object,
        http_status=http_status,
        error_type=error_type,
        trigger=trigger,
        search=search,
        start_date=start_date,
        end_date=end_date,
        include_children=include_children or trigger == "sub_workflow",
    )
    recs, total = ExecutionRepository(db).list_page(
        ids,
        filters=filters,
        sort_by=sort_by,
        sort_dir=sort_dir,
        page=page,
        page_size=size,
    )
    wf_ids = {r.workflow_id for r in recs if r.workflow_id}
    u_ids = {r.user_id for r in recs if r.user_id is not None}
    names = {
        wid: name
        for wid, name in db.execute(
            select(WorkflowRecord.id, WorkflowRecord.name).where(
                WorkflowRecord.id.in_(wf_ids)
            )
        ).all() if wf_ids
    }
    user_emails = {
        uid: email
        for uid, email in db.execute(
            select(User.id, User.email).where(
                User.id.in_(u_ids)
            )
        ).all() if u_ids
    }
    perms = batch_permissions(db, wf_ids, user)
    # Pre-batch search dependencies to eliminate N+1 queries during list serialization
    from collections import defaultdict

    rec_ids = [r.id for r in recs if r.id]
    staged_by_exec: dict[str, list[Any]] = defaultdict(list)
    api_by_exec: dict[str, list[Any]] = defaultdict(list)
    err_by_exec: dict[str, list[Any]] = defaultdict(list)

    if search and search.strip() and rec_ids:
        term = search.strip()
        from app.services.telemetry_service import parse_datetime_query
        parsed_dt = parse_datetime_query(term)
        date_win = parsed_dt.get("window") if parsed_dt else None
        dt_start, dt_end = date_win if date_win else (None, None)

        try:
            from app.models.staged_record import StagedContactRecord
            staged_filters = [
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
                staged_filters.append(StagedContactRecord.created_at.between(dt_start, dt_end))

            for s in db.scalars(
                select(StagedContactRecord).where(
                    StagedContactRecord.execution_id.in_(rec_ids),
                    or_(*staged_filters),
                ).limit(300)
            ).all():
                if s.execution_id:
                    staged_by_exec[s.execution_id].append(s)
        except Exception:
            logger.warning(
                "staged-record enrichment failed term=%r", term, exc_info=True
            )

        try:
            api_filters = [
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
                api_filters.append(ApiRequestTelemetry.created_at.between(dt_start, dt_end))

            for r in db.scalars(
                select(ApiRequestTelemetry).where(
                    ApiRequestTelemetry.execution_id.in_(rec_ids),
                    or_(*api_filters),
                ).limit(300)
            ).all():
                if r.execution_id:
                    api_by_exec[r.execution_id].append(r)
        except Exception:
            logger.warning(
                "API-telemetry enrichment failed term=%r", term, exc_info=True
            )

        try:
            from app.models.error_event import ErrorEvent
            err_filters = [
                ErrorEvent.message.icontains(term, autoescape=True),
                ErrorEvent.title.icontains(term, autoescape=True),
                ErrorEvent.code.icontains(term, autoescape=True),
            ]
            if dt_start and dt_end:
                err_filters.append(ErrorEvent.created_at.between(dt_start, dt_end))

            for e in db.scalars(
                select(ErrorEvent).where(
                    ErrorEvent.execution_id.in_(rec_ids),
                    or_(*err_filters),
                ).limit(300)
            ).all():
                if e.execution_id:
                    err_by_exec[e.execution_id].append(e)
        except Exception:
            logger.warning(
                "error-event enrichment failed term=%r", term, exc_info=True
            )

    items = [
        _to_dict(
            r,
            wf_name=names.get(r.workflow_id, r.workflow_id[:8] if r.workflow_id else "Untitled"),
            search=search,
            user_email=user_emails.get(r.user_id),
            db=db,
            preloaded_staged=staged_by_exec.get(r.id, []),
            preloaded_api_reqs=api_by_exec.get(r.id, []),
            preloaded_errors=err_by_exec.get(r.id, []),
            redact_search_values=perms.get(r.workflow_id) not in ("owner", "edit"),
        )
        for r in recs
    ]
    return ok(items, {"page": page, "pageSize": size, "total": total})


@router.get("/api/executions/error-types")
def list_execution_error_types(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return error categories that actually occur in accessible executions.

    The UI used to hard-code a stale taxonomy, so filters such as
    ``AUTH_ERROR`` never matched the canonical ``AUTHENTICATION_ERROR``.
    Returning observed values keeps both legacy rows and the current
    taxonomy filterable.
    """
    ids = accessible_ids(db, user)
    if not ids:
        return ok([])

    rows = ExecutionRepository(db).count_error_types(ids)
    return ok([
        {"value": error_type, "count": count}
        for error_type, count in rows
    ])


@router.get("/api/executions/export")
def export_executions_csv(
    workflow_id: str | None = None,
    status: str | None = None,
    connector: str | None = None,
    source_object: str | None = None,
    destination_object: str | None = None,
    http_status: int | None = None,
    error_type: str | None = None,
    trigger: str | None = None,
    search: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Export filtered execution logs as a secure, tenant-scoped CSV with formula protection."""
    from fastapi.responses import Response
    import csv
    import io

    ids = accessible_ids(db, user)
    if not ids:
        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(["execution_id", "timestamp", "workflow_name", "status", "duration_ms", "source_connector", "destination_connector", "http_method", "http_status_code", "records_read", "records_processed", "records_failed", "retry_count", "error_summary"])
        return Response(
            content=output.getvalue(),
            media_type="text/csv",
            headers={
                "Content-Disposition": 'attachment; filename="flowsmith-executions-export.csv"',
                "X-Export-Truncated": "false",
                "X-Export-Limit": str(EXPORT_ROW_LIMIT),
            },
        )

    filters = _execution_filters(
        workflow_id=workflow_id,
        status=status,
        connector=connector,
        source_object=source_object,
        destination_object=destination_object,
        http_status=http_status,
        error_type=error_type,
        trigger=trigger,
        search=search,
        start_date=start_date,
        end_date=end_date,
    )
    recs = ExecutionRepository(db).list_for_export(
        ids,
        filters=filters,
        limit=EXPORT_ROW_LIMIT + 1,
    )
    truncated = len(recs) > EXPORT_ROW_LIMIT
    if truncated:
        recs = recs[:EXPORT_ROW_LIMIT]
    names = {
        wid: name
        for wid, name in db.execute(
            select(WorkflowRecord.id, WorkflowRecord.name).where(
                WorkflowRecord.id.in_({r.workflow_id for r in recs})
            )
        ).all() if recs
    }

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "execution_id",
        "timestamp",
        "workflow_name",
        "status",
        "duration_ms",
        "source_connector",
        "destination_connector",
        "http_method",
        "http_status_code",
        "records_read",
        "records_processed",
        "records_failed",
        "retry_count",
        "error_type",
        "error_summary",
    ])

    for r in recs:
        d = _to_dict(r)
        wf_name = names.get(r.workflow_id, r.workflow_id)
        writer.writerow([
            sanitize_csv_cell(d["id"]),
            sanitize_csv_cell(d["started_at"].isoformat() if d["started_at"] else ""),
            sanitize_csv_cell(wf_name),
            sanitize_csv_cell(d["status"]),
            sanitize_csv_cell(d["duration_ms"]),
            sanitize_csv_cell(d["source_connector"]),
            sanitize_csv_cell(d["destination_connector"]),
            sanitize_csv_cell(d["http_method"] or ""),
            sanitize_csv_cell(d["http_status_code"] or ""),
            sanitize_csv_cell(d["records_read"]),
            sanitize_csv_cell(d["records_processed"]),
            sanitize_csv_cell(d["records_failed"]),
            sanitize_csv_cell(d["retry_count"]),
            sanitize_csv_cell(d["error_type"] or ""),
            sanitize_csv_cell(d["error_summary"] or ""),
        ])

    log_event(
        db,
        EXECUTION_EXPORT,
        target_type="executions",
        target_id="filtered",
        user_id=user.id,
        detail={
            "count": len(recs),
            "truncated": truncated,
            "limit": EXPORT_ROW_LIMIT,
            "filters": {
                "workflow_id": workflow_id,
                "status": status,
                "connector": connector,
            },
        },
    )

    return Response(
        content=output.getvalue(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="flowsmith-executions-export.csv"',
            "X-Export-Truncated": "true" if truncated else "false",
            "X-Export-Limit": str(EXPORT_ROW_LIMIT),
        },
    )



@router.get("/api/executions/{execution_id}/status")
def get_execution_status(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Lightweight execution poll endpoint.

    The full execution payload includes the workflow snapshot, trace and
    results. A canvas polling every run does not need those on every tick;
    this endpoint keeps terminal-state polling cheap under concurrency.
    """
    rec = ExecutionRepository(db).get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    return ok({
        "id": rec.id,
        "status": rec.status,
        "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
        "duration_ms": rec.duration_ms,
        "queue_wait_ms": rec.queue_wait_ms,
        "error_summary": rec.error_summary,
    })


def _live_progress_from_events(
    db: Session,
    execution_id: str,
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Derive partial trace steps and node statuses from streamed events mid-run."""
    from app.eventbus import bus
    from app.models import ExecutionEvent

    rows = db.scalars(
        select(ExecutionEvent)
        .where(ExecutionEvent.execution_id == execution_id)
        .order_by(ExecutionEvent.seq)
        .limit(2000)
    ).all()

    live_trace: list[dict[str, Any]] = []
    live_statuses: dict[str, str] = {}
    seen_step_ids: set[str] = set()

    if rows:
        for row in rows:
            if row.node_id and row.status:
                live_statuses[row.node_id] = row.status
            if row.event == "node.step" and isinstance(row.payload, dict):
                step = dict(row.payload)
                step_id = str(step.get("step_id") or f"{step.get('node_id', '')}:{len(live_trace)}")
                if step_id not in seen_step_ids:
                    seen_step_ids.add(step_id)
                    live_trace.append(step)
    else:
        for ev in bus.drain(execution_id, 0):
            nid = ev.get("node_id")
            st = ev.get("status")
            if nid and st:
                live_statuses[nid] = st
            step = ev.get("step")
            if isinstance(step, dict) and step.get("node_id"):
                step_copy = dict(step)
                step_id = str(step_copy.get("step_id") or f"{step_copy['node_id']}:{len(live_trace)}")
                if step_id not in seen_step_ids:
                    seen_step_ids.add(step_id)
                    live_trace.append(step_copy)

    return live_trace, live_statuses


@router.get("/api/executions/{execution_id}")
def get_execution(
    execution_id: str,
    full: bool = False,
    include_trace: bool = True,
    trace_offset: int = Query(default=0, ge=0),
    trace_limit: int | None = Query(default=None, ge=1, le=TRACE_PAGE_MAX_LIMIT),
    trace_all: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Execution detail with a bounded trace by default.

    Non-full responses return at most 200 trace rows plus
    ``trace_pagination``; page with ``trace_offset``/``trace_limit`` or pass
    ``trace_all=true`` to opt into the legacy full preview. ``full=true``
    keeps the audit payload. ``include_trace=false`` returns ``run_preview``
    (per-node status/duration/counts) so canvases can render without loading
    the trace at all.
    """
    repo = ExecutionRepository(db)
    if full:
        rec = repo.get(execution_id)
    else:
        # Avoid loading the multi-MB trace/results columns; the non-full
        # response uses bounded results_preview and a paged trace slice.
        rec = repo.get_without_trace(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    from app.models.workflow import WorkflowRecord
    wf_rec = db.get(WorkflowRecord, rec.workflow_id)
    workflow_name = wf_rec.name if wf_rec else rec.workflow_id

    if full:
        results_payload = rec.results
    else:
        results_payload = rec.results_preview
        if results_payload is None:
            # Legacy rows created before the preview column: build it once
            # and persist it so later detail loads stay small.
            results_payload = preview_sanitize(rec.results)
            if results_payload is not None:
                rec.results_preview = results_payload
                try:
                    db.commit()
                except Exception:
                    db.rollback()

    results_outputs = (
        results_payload.get("outputs")
        if isinstance(results_payload, dict)
        else {}
    )
    results_inputs = (
        results_payload.get("inputs")
        if isinstance(results_payload, dict)
        else {}
    )
    include_trace_payload = full or include_trace
    trace_pagination: dict[str, Any] | None = None
    if include_trace_payload and full:
        trace = [dict(s) for s in (rec.trace or [])]
    elif include_trace_payload:
        total_trace = repo.count_trace_rows(execution_id)
        remaining = max(total_trace - trace_offset, 0)
        if trace_all:
            effective_limit = min(remaining, TRACE_PREVIEW_MAX_ROWS)
        elif trace_limit is not None:
            effective_limit = min(trace_limit, TRACE_PREVIEW_MAX_ROWS)
        else:
            effective_limit = min(remaining, TRACE_DEFAULT_PAGE_LIMIT)
        trace = (
            repo.get_trace_page(
                execution_id,
                offset=trace_offset,
                limit=effective_limit,
                include_payloads=True,
            )
            if effective_limit > 0
            else []
        )
        trace_pagination = _trace_pagination(
            total=total_trace,
            offset=trace_offset,
            returned=len(trace),
            limit=effective_limit,
        )
    else:
        trace = []

    node_statuses = dict(rec.node_statuses or {})
    if rec.status in ("queued", "running", "cancelling") and not trace:
        live_trace, live_statuses = _live_progress_from_events(db, execution_id)
        if live_trace and include_trace_payload:
            if not full and trace_offset == 0:
                live_limit = (
                    TRACE_PREVIEW_MAX_ROWS
                    if trace_all
                    else (trace_limit or TRACE_DEFAULT_PAGE_LIMIT)
                )
                trace = live_trace[:live_limit]
                if trace_pagination is None:
                    trace_pagination = _trace_pagination(
                        total=len(live_trace),
                        offset=0,
                        returned=len(trace),
                        limit=live_limit,
                    )
            elif full:
                trace = live_trace
        if not node_statuses and live_statuses:
            node_statuses = live_statuses
    if include_trace_payload and (
        (results_outputs and isinstance(results_outputs, dict))
        or (results_inputs and isinstance(results_inputs, dict))
    ):
        for step in trace:
            nid = step.get("node_id")
            if not step.get("outputs") and results_outputs and isinstance(results_outputs, dict) and nid in results_outputs:
                step["outputs"] = results_outputs[nid]
            if not step.get("inputs") and results_inputs and isinstance(results_inputs, dict) and nid in results_inputs:
                step["inputs"] = results_inputs[nid]

    raw_results = results_payload
    raw_wf_data = rec.workflow_data

    if not full:
        if include_trace_payload:
            trace = _preview_trace_rows(trace)
        # results_payload is already a bounded preview (or None).
        raw_wf_data = preview_sanitize(raw_wf_data)

    trace = redact_trace_steps(trace) if trace else []

    data = {
        **_to_dict(rec, wf_name=workflow_name),
        "results": redact_results(raw_results),
        "node_statuses": node_statuses,
        "trace": trace,
        "workflow_data": redact_sensitive(raw_wf_data),
    }
    if include_trace_payload and not full:
        data["trace_pagination"] = trace_pagination
    elif not include_trace_payload:
        preview = repo.get_run_preview(execution_id)
        for node_id, node_status in node_statuses.items():
            preview.setdefault(node_id, {
                "status": node_status,
                "durationMs": None,
                "inputCount": 0,
                "outputCount": 0,
                "note": None,
                "error": None,
            })
        data["run_preview"] = redact_sensitive(preview)
    return ok(data)


@router.get("/api/executions/{execution_id}/export")
def export_execution(
    execution_id: str,
    format: str = "json",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Export execution trace and results as downloadable JSON or CSV audit file."""
    from fastapi.responses import Response

    rec = ExecutionRepository(db).get(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    results_outputs = (rec.results or {}).get("outputs") if isinstance(rec.results, dict) else {}
    trace = [dict(s) for s in (rec.trace or [])]
    if results_outputs and isinstance(results_outputs, dict):
        for step in trace:
            nid = step.get("node_id")
            if nid in results_outputs and results_outputs[nid] and not step.get("outputs"):
                step["outputs"] = results_outputs[nid]
    trace = redact_trace_steps(trace)

    data = {
        **_to_dict(rec),
        "results": redact_results(rec.results),
        "node_statuses": rec.node_statuses,
        "trace": trace,
        "workflow_data": redact_sensitive(rec.workflow_data),
    }

    if format.lower() == "csv":
        import csv
        import io

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow([
            "step_index", "node_id", "node_type", "status",
            "duration_ms", "started_at", "attempts", "retries",
            "error_code", "error_message", "note",
        ])
        for idx, step in enumerate(trace, 1):
            err = step.get("error") or {}
            writer.writerow([
                idx,
                step.get("node_id", ""),
                step.get("node_type", ""),
                step.get("status", ""),
                step.get("duration_ms", 0),
                step.get("started_at", ""),
                step.get("attempts", 1),
                step.get("retries", 0),
                err.get("code", "") if isinstance(err, dict) else "",
                err.get("message", str(err)) if isinstance(err, dict) else str(err),
                step.get("note", ""),
            ])
        csv_content = output.getvalue()
        filename = f"execution-{execution_id[:8]}-trace.csv"
        return Response(
            content=csv_content,
            media_type="text/csv",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    import json
    json_content = json.dumps(data, indent=2, default=str)
    filename = f"execution-{execution_id[:8]}-audit.json"
    return Response(
        content=json_content,
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/api/executions/{execution_id}/items")
def get_execution_items(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    page: int = 1,
    pageSize: int = 50,
) -> dict:
    """Paginated per-node snapshots (spec 9; polled by the canvas in M5)."""
    rec = ExecutionRepository(db).get_with_results(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    outputs: dict = (rec.results or {}).get("outputs", {})
    statuses: dict = rec.node_statuses or {}
    total = len(outputs)
    page, size = page_params(page=page, pageSize=pageSize)
    start = (page - 1) * size
    # Redact only the requested page; redacting every node before slicing
    # wasted work proportional to the whole execution payload.
    snapshots = [
        {
            "node_id": nid,
            "status": statuses.get(nid, "success"),
            "outputs": redact_sensitive(outputs.get(nid, {})),
        }
        for nid in list(outputs)[start : start + size]
    ]
    return ok(
        snapshots,
        {"page": page, "pageSize": size, "total": total},
    )


def _has_truncation_marker(value: Any, _depth: int = 0) -> bool:
    """Return True when a payload contains preview/_cap truncation markers."""
    if _depth > 25:
        return False
    if isinstance(value, str):
        return (
            (value.startswith("[") and value.endswith(" more items truncated]"))
            or value.startswith("[truncated] (")
        )
    if isinstance(value, dict):
        if value.get("_truncated") is True or "[truncated]" in value:
            return True
        return any(_has_truncation_marker(v, _depth + 1) for v in value.values())
    if isinstance(value, list):
        return any(_has_truncation_marker(v, _depth + 1) for v in value)
    return False


def _reconstruct_untruncated_step_output(step_payloads: list[Any]) -> Any | None:
    """Recover untruncated node output from step records/events when complete."""
    valid = [p for p in step_payloads if p is not None]
    if not valid or any(_has_truncation_marker(p) for p in valid):
        return None
    if len(valid) == 1:
        return valid[0]
    merged_main: list[Any] = []
    for entry in valid:
        if isinstance(entry, dict) and isinstance(entry.get("main"), list):
            merged_main.extend(entry["main"])
        elif isinstance(entry, list):
            merged_main.extend(entry)
        else:
            merged_main.append(entry)
    return {"main": merged_main}


def _reconstruct_step_or_event_output(
    db: Session,
    rec: Execution,
    execution_id: str,
    node_id: str,
) -> tuple[bool, Any, bool]:
    """Recover an untruncated node output from step rows/events (legacy fallback)."""
    step_rows = db.scalars(
        select(ExecutionStep.outputs)
        .where(
            ExecutionStep.execution_id == execution_id,
            ExecutionStep.node_id == node_id,
            ExecutionStep.outputs.is_not(None),
        )
        .order_by(ExecutionStep.sequence_number.asc())
    ).all()
    recovered = _reconstruct_untruncated_step_output(list(step_rows))
    if recovered is not None:
        return True, recovered, False

    from app.eventbus import bus
    from app.models import ExecutionEvent

    event_rows = db.scalars(
        select(ExecutionEvent)
        .where(
            ExecutionEvent.execution_id == execution_id,
            ExecutionEvent.node_id == node_id,
            ExecutionEvent.event.in_(("node.step", "node.completed")),
        )
        .order_by(ExecutionEvent.seq.asc())
    ).all()
    event_outputs: list[Any] = []
    saw_node_event = bool(event_rows)
    for row in event_rows:
        if row.event == "node.step" and isinstance(row.payload, dict) and row.payload.get("outputs") is not None:
            event_outputs.append(row.payload["outputs"])
    if not saw_node_event:
        for ev in bus.drain(execution_id, 0):
            if ev.get("node_id") != node_id:
                continue
            ev_name = ev.get("event")
            if ev_name in ("node.step", "node.completed"):
                saw_node_event = True
            step = ev.get("step")
            if ev_name == "node.step" and isinstance(step, dict) and step.get("outputs") is not None:
                event_outputs.append(step["outputs"])

    recovered_from_events = _reconstruct_untruncated_step_output(event_outputs)
    if recovered_from_events is not None:
        return True, recovered_from_events, saw_node_event
    return False, None, saw_node_event


def _ensure_paged_output_meta(
    db: Session,
    repo: ExecutionRepository,
    rec: Execution,
    execution_id: str,
    node_id: str,
) -> dict[str, Any] | None:
    """Return paged metadata, persisting DB/event-resident outputs on first use."""
    meta = get_node_output_meta(execution_id, node_id)
    if meta is not None:
        return meta
    output: Any = None
    found_output, raw_out = repo.get_node_output(execution_id, node_id)
    if found_output:
        is_marker = isinstance(raw_out, dict) and bool(
            raw_out.get("_spilled_to_object_store") or raw_out.get("_payload_pruned")
        )
        if not is_marker:
            output = raw_out
    if output is None:
        ok_recovered, recovered, _ = _reconstruct_step_or_event_output(
            db, rec, execution_id, node_id
        )
        if ok_recovered:
            output = recovered
    if output is None:
        return None
    try:
        store_node_output(
            execution_id,
            node_id,
            output,
            allow_chunked=True,
            force_chunked=True,
        )
    except Exception:
        logger.warning(
            "failed to persist paged node output execution=%s node=%s",
            execution_id,
            node_id,
            exc_info=True,
        )
        return None
    return get_node_output_meta(execution_id, node_id)


@router.get("/api/executions/{execution_id}/nodes/{node_id}/output")
def get_execution_node_output(
    execution_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return the complete stored output for one node (legacy full endpoint).

    New UI surfaces use the paged ``.../output/meta`` + ``.../output/items``
    endpoints so multi-MB payloads are never loaded into the browser at once.
    This endpoint remains the explicit full-read compatibility path.
    """
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    found_output, raw_out = repo.get_node_output(execution_id, node_id)
    if found_output:
        is_spilled = isinstance(raw_out, dict) and bool(raw_out.get("_spilled_to_object_store"))
        is_pruned = isinstance(raw_out, dict) and bool(raw_out.get("_payload_pruned"))
        if not is_spilled and not is_pruned and not _has_truncation_marker(raw_out):
            return ok({
                "node_id": node_id,
                "output": redact_sensitive(raw_out),
            })

    try:
        cached_output = load_node_output(execution_id, node_id)
        return ok({
            "node_id": node_id,
            "output": redact_sensitive(cached_output),
        })
    except FileNotFoundError:
        pass
    except Exception:
        logger.warning(
            "failed to read ObjectStore node output for execution=%s node=%s",
            execution_id,
            node_id,
            exc_info=True,
        )

    recovered, recovered_output, saw_node_event = _reconstruct_step_or_event_output(
        db, rec, execution_id, node_id
    )
    if recovered:
        return ok({
            "node_id": node_id,
            "output": redact_sensitive(recovered_output),
        })
    if saw_node_event and rec.status in ("queued", "running", "cancelling"):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Full node output is not available yet while execution is still running.",
        )
    if found_output and isinstance(raw_out, dict) and raw_out.get("_payload_pruned"):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            "Full node output was removed by the retention policy.",
        )
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.")


@router.get("/api/executions/{execution_id}/nodes/{node_id}/output/meta")
def get_execution_node_output_meta(
    execution_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Compact metadata/schema for a node output's paged data views."""
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    meta = _ensure_paged_output_meta(db, repo, rec, execution_id, node_id)
    if meta is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.")
    return ok(meta)


@router.get("/api/executions/{execution_id}/nodes/{node_id}/output/items")
def get_execution_node_output_items(
    execution_id: str,
    node_id: str,
    path: str = "",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=500),
    search: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Server-paged slice of one chunked array in a node output."""
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    if _ensure_paged_output_meta(db, repo, rec, execution_id, node_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.")
    try:
        page = get_node_output_page(
            execution_id,
            node_id,
            path=path,
            offset=offset,
            limit=limit,
            search=search,
            item_transform=redact_sensitive,
        )
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc.args[0] if exc.args else exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.") from exc
    if page is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.")
    return ok({
        "node_id": node_id,
        "path": page.path,
        "items": page.items,
        "total": page.total,
        "offset": page.offset,
        "limit": page.limit,
        "has_more": page.has_more,
        "next_offset": page.next_offset,
        "columns": page.columns,
        "item_type": page.item_type,
    })


@router.get("/api/executions/{execution_id}/nodes/{node_id}/output/download")
def download_execution_node_output(
    execution_id: str,
    node_id: str,
    path: str = "",
    format: str = "json",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Any:
    """Stream a redacted node-output array as JSON, NDJSON or CSV."""
    from fastapi.responses import StreamingResponse

    fmt = (format or "json").lower()
    if fmt not in ("json", "ndjson", "csv"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "format must be json, ndjson or csv.")
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    if _ensure_paged_output_meta(db, repo, rec, execution_id, node_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.")
    try:
        entry, chunk_iter = iter_chunk_payloads(execution_id, node_id, path=path)
    except KeyError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc.args[0] if exc.args else exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Node output not found.") from exc
    selected_path = str(entry.get("path") or "")
    suffix = "csv" if fmt == "csv" else ("ndjson" if fmt == "ndjson" else "json")
    safe_path = (selected_path or "root").strip("/").replace("/", "-").replace("~", "_")[:60] or "root"
    filename = f"execution-{execution_id[:8]}-{node_id}-{safe_path}.{suffix}".replace('"', "")

    def stream() -> Any:
        if fmt == "json":
            yield b"["
            first = True
            for chunk in chunk_iter:
                for raw_item in chunk["items"]:
                    item = redact_sensitive(raw_item)
                    piece = json.dumps(item, ensure_ascii=False, default=str)
                    if first:
                        yield piece.encode("utf-8")
                        first = False
                    else:
                        yield ("," + piece).encode("utf-8")
            yield b"]"
            return
        if fmt == "ndjson":
            for chunk in chunk_iter:
                for raw_item in chunk["items"]:
                    item = redact_sensitive(raw_item)
                    yield (json.dumps(item, ensure_ascii=False, default=str) + "\n").encode("utf-8")
            return
        import csv
        import io

        columns = list(entry.get("columns") or [])
        if not columns:
            columns = ["value"]
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(columns)
        yield buffer.getvalue().encode("utf-8")
        buffer.seek(0)
        buffer.truncate(0)
        for chunk in chunk_iter:
            for raw_item in chunk["items"]:
                item = redact_sensitive(raw_item)
                if isinstance(item, dict):
                    row = []
                    for col in columns:
                        value = item.get(col, "")
                        if isinstance(value, (dict, list)):
                            value = json.dumps(value, ensure_ascii=False, default=str)
                        row.append(sanitize_csv_cell(value) if isinstance(value, str) else value)
                else:
                    if isinstance(item, (dict, list)):
                        item = json.dumps(item, ensure_ascii=False, default=str)
                    row = [sanitize_csv_cell(item) if isinstance(item, str) else item]
                writer.writerow(row)
            if buffer.tell():
                yield buffer.getvalue().encode("utf-8")
                buffer.seek(0)
                buffer.truncate(0)

    media = {
        "json": "application/json",
        "ndjson": "application/x-ndjson",
        "csv": "text/csv",
    }[fmt]
    return StreamingResponse(
        stream(),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/executions/{execution_id}/trace")
def get_execution_trace(
    execution_id: str,
    full: bool = False,
    offset: int = Query(default=0, ge=0),
    limit: int | None = Query(default=None, ge=1, le=TRACE_PAGE_MAX_LIMIT),
    include_payloads: bool = True,
    all: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Step-by-step run log for the debugger (M8 + Phase 13): each step
    records the node's inputs, outputs, error, status, duration and the
    structured attempt/retry counts. Sensitive-looking keys are masked.

    Large traces are paginated by default (200 rows) so legacy callers never
    pull multi-MB per-record responses unexpectedly. Use ``offset``/``limit``
    to stream pages, ``include_payloads=false`` for lightweight metadata,
    ``full=true`` to keep every row's full payloads, or ``all=true`` to
    explicitly request every preview row (both capped at 5000).
    """
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    total = repo.count_trace_rows(execution_id)
    remaining = max(total - offset, 0)
    if limit is not None:
        effective_limit = min(limit, TRACE_PREVIEW_MAX_ROWS)
    elif all or full or not include_payloads:
        effective_limit = min(remaining, TRACE_PREVIEW_MAX_ROWS)
    else:
        effective_limit = min(remaining, TRACE_DEFAULT_PAGE_LIMIT)

    if effective_limit <= 0:
        rows: list[dict[str, Any]] = []
    else:
        rows = repo.get_trace_page(
            execution_id,
            offset=offset,
            limit=effective_limit,
            include_payloads=include_payloads,
        )
    if include_payloads:
        if not full:
            rows = _preview_trace_rows(rows)
        rows = _fill_trace_payloads_from_results(repo, execution_id, rows)
    trace = redact_trace_steps(rows) if rows else []
    return ok({
        "steps": trace,
        "pagination": _trace_pagination(
            total=total,
            offset=offset,
            returned=len(trace),
            limit=effective_limit,
        ),
    })


@router.get("/api/executions/{execution_id}/flamegraph")
def get_execution_flamegraph_endpoint(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return hierarchical waterfall/flamegraph data structure for the execution (Roadmap Initiative C)."""
    from app.telemetry.flamegraph import generate_execution_flamegraph

    rec = ExecutionRepository(db).get_with_trace(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    trace = [dict(s) for s in (rec.trace or [])]
    flamegraph_data = generate_execution_flamegraph(trace)
    return ok(flamegraph_data)


@router.get("/api/executions/{execution_id}/steps")
def get_execution_steps(
    execution_id: str,
    offset: int = Query(default=0, ge=0),
    limit: int | None = Query(default=None, ge=1, le=TRACE_PAGE_MAX_LIMIT),
    all: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return structured DAG step telemetry for an execution.

    Per-record runs are capped at 200 rows by default; pass
    ``offset``/``limit`` to page or ``all=true`` for the legacy full list.
    The response always carries ``meta.total``/``has_more``/``next_offset``.
    """
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    can_edit = _can_edit_execution(db, rec, user)
    total_steps = repo.count_steps(execution_id)
    effective_limit = (
        None
        if all
        else (limit if limit is not None else TRACE_DEFAULT_PAGE_LIMIT)
    )

    if total_steps:
        step_rows = repo.list_steps(
            execution_id,
            include_payload=can_edit,
            offset=offset,
            limit=effective_limit,
        )
        data = [
            {
                "id": s.id,
                "node_id": s.node_id,
                "node_type": s.node_type,
                "step_name": s.step_name,
                "sequence_number": s.sequence_number,
                "status": s.status,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "duration_ms": s.duration_ms,
                "input_record_count": s.input_record_count,
                "output_record_count": s.output_record_count,
                "created_record_count": s.created_record_count,
                "updated_record_count": s.updated_record_count,
                "skipped_record_count": s.skipped_record_count,
                "failed_record_count": s.failed_record_count,
                "error_type": s.error_type,
                "error_code": s.error_code,
                "error_message": s.error_message,
                "retry_count": s.retry_count,
                "metadata": (getattr(s, "error_details", None) or getattr(s, "step_metadata", None)) if can_edit else None,
                "inputs": getattr(s, "inputs", None) if can_edit else None,
                "outputs": getattr(s, "outputs", None) if can_edit else None,
            }
            for s in step_rows
        ]
        payload = [preview_sanitize(row) for row in data]
        return ok(
            payload,
            _trace_pagination(
                total=total_steps,
                offset=offset,
                returned=len(payload),
                limit=effective_limit,
            ),
        )

    # Fallback to rec.trace for runs executed prior to telemetry table migration
    stored_trace = repo.get_trace_value(execution_id) or []
    original_total = len(stored_trace)
    end = None if effective_limit is None else offset + effective_limit
    selected = stored_trace[offset:end]
    trace = redact_trace_steps(
        _preview_trace_rows([dict(s) for s in selected if isinstance(s, dict)])
    )
    return ok(
        trace,
        _trace_pagination(
            total=original_total,
            offset=offset,
            returned=len(trace),
            limit=effective_limit,
        ),
    )


@router.get("/api/executions/{execution_id}/transaction")
def get_execution_transaction(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Transaction-style step cards for the execution detail page.

    Groups per-item trace rows by node so each executed step gets one card,
    and attaches the outbound request/response captures when available.
    Payloads are deliberately capped: this endpoint feeds the default log
    view, not the full debugger/export path.
    """
    repo = ExecutionRepository(db)
    rec = repo.get_for_transaction(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    can_edit = _can_edit_execution(db, rec, user)

    workflow_data = rec.workflow_data or {}
    nodes = {
        n.get("id"): n
        for n in (workflow_data.get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }
    # Interactive log view: prefer the stored bounded results preview instead
    # of decoding/sanitizing a multi-MB full results envelope. Legacy rows
    # without a preview fall back to the full results column.
    preview_results = rec.results_preview
    used_preview = preview_results is not None
    if used_preview:
        results = preview_results if isinstance(preview_results, dict) else {}
    else:
        full_results = repo.get_results_value(execution_id)
        results = full_results if isinstance(full_results, dict) else {}
    result_inputs = results.get("inputs") if isinstance(results.get("inputs"), dict) else {}
    result_outputs = results.get("outputs") if isinstance(results.get("outputs"), dict) else {}

    def safe(value: Any) -> Any:
        if value is None:
            return None
        # Keep moderately sized result sets complete; only oversized payloads
        # collapse to a first-5 / last-3 preview.
        return preview_with_budget(value)

    grouped: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    trace_metadata = repo.list_trace_metadata(execution_id)

    for raw_step in trace_metadata:
        if not isinstance(raw_step, dict) and not hasattr(raw_step, "get"):
            continue
        node_id = raw_step.get("node_id")
        if not node_id:
            continue
        node_snapshot = nodes.get(node_id) or {}
        if node_id not in grouped:
            order.append(node_id)
            grouped[node_id] = {
                "node_id": node_id,
                "node_type": raw_step.get("node_type") or node_snapshot.get("type") or "unknown",
                "name": node_snapshot.get("name")
                or (node_snapshot.get("settings") or {}).get("label")
                or str(node_id).replace("_", " ").title(),
                "status": "success",
                "started_at": raw_step.get("started_at"),
                "duration_ms": 0.0,
                "iterations": 0,
                "error": None,
                "note": None,
            }
        entry = grouped[node_id]
        entry["iterations"] += 1
        try:
            entry["duration_ms"] += float(raw_step.get("duration_ms") or 0.0)
        except (TypeError, ValueError):
            pass
        step_status = str(raw_step.get("status") or "success").lower()
        if step_status in ("error", "failed"):
            entry["status"] = "failed"
            entry["error"] = safe(raw_step.get("error") or raw_step.get("error_message"))
        elif entry["status"] != "failed" and step_status in ("running", "waiting", "waiting_approval"):
            entry["status"] = step_status
        elif entry["status"] not in ("failed", "running", "waiting", "waiting_approval") and step_status == "skipped":
            entry["status"] = "skipped"
        if raw_step.get("note") and not entry["note"]:
            entry["note"] = raw_step.get("note")

    recent_node_ids = order
    request_counts: dict[str, int] = {}
    request_rows_by_node: dict[str, list[Any]] = {}
    if recent_node_ids:
        request_counts = {
            nid: int(count)
            for nid, count in db.execute(
                select(ApiRequestTelemetry.node_id, func.count(ApiRequestTelemetry.id))
                .where(
                    ApiRequestTelemetry.execution_id == execution_id,
                    ApiRequestTelemetry.node_id.in_(recent_node_ids),
                )
                .group_by(ApiRequestTelemetry.node_id)
            ).all()
            if nid
        }
        # One bounded query for every node: windowed in SQL to the earliest
        # 10 captures per node instead of loading thousands of loop payloads.
        for req in repo.list_api_request_heads(
            execution_id, recent_node_ids, per_node=10
        ):
            if not req.node_id:
                continue
            request_rows_by_node.setdefault(req.node_id, []).append(req)

    safe_inputs = result_inputs if isinstance(result_inputs, dict) else {}
    safe_outputs = result_outputs if isinstance(result_outputs, dict) else {}
    for node_id in recent_node_ids:
        entry = grouped[node_id]
        node_snapshot = nodes.get(node_id) or {}
        request_rows = request_rows_by_node.get(node_id, [])
        entry["request_count"] = request_counts.get(node_id, 0)
        entry["parameters"] = safe(node_snapshot.get("parameters")) if can_edit else None
        entry["inputs"] = safe(safe_inputs.get(node_id)) if can_edit else None
        entry["outputs"] = safe(safe_outputs.get(node_id)) if can_edit else None
        entry["requests"] = [
            {
                "id": req.id,
                "http_method": req.http_method,
                "endpoint_url": req.endpoint_url,
                "http_status_code": req.http_status_code,
                "request_headers": safe(req.request_headers) if can_edit else None,
                "request_payload": safe(req.request_payload) if can_edit else None,
                "response_headers": safe(req.response_headers) if can_edit else None,
                "response_payload": safe(req.response_payload) if can_edit else None,
                "duration_ms": req.duration_ms,
                "error_message": req.error_message,
                "is_truncated": bool(req.is_truncated),
                "created_at": req.created_at.isoformat() if req.created_at else None,
            }
            for req in request_rows
        ]

    needs_trace_payload = (
        can_edit
        and not used_preview
        and any(
            grouped[nid]["inputs"] is None or grouped[nid]["outputs"] is None
            for nid in recent_node_ids
        )
    )
    full_trace = (
        (repo.get_trace_value(execution_id) or []) if needs_trace_payload else []
    )
    steps = []
    for node_id in recent_node_ids:
        entry = grouped[node_id]
        # Fall back to the final trace row's payload when the results map
        # does not carry this node (older executions).
        if can_edit and (entry["inputs"] is None or entry["outputs"] is None):
            for raw_step in reversed(full_trace):
                if isinstance(raw_step, dict) and raw_step.get("node_id") == node_id:
                    if entry["inputs"] is None:
                        entry["inputs"] = safe(raw_step.get("inputs"))
                    if entry["outputs"] is None:
                        entry["outputs"] = safe(raw_step.get("outputs"))
                    break
        steps.append(entry)

    return ok({
        "execution_id": rec.id,
        "workflow_id": rec.workflow_id,
        "status": rec.status,
        "started_at": rec.started_at.isoformat() if rec.started_at else None,
        "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
        "duration_ms": rec.duration_ms,
        "steps": steps,
    })


@router.get("/api/executions/{execution_id}/timeline")
def get_execution_timeline(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return chronological DAG timeline events for execution inspection."""
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    can_edit = _can_edit_execution(db, rec, user)

    events: list[dict[str, Any]] = []

    # 1. Trigger / Enqueued event
    if rec.started_at:
        events.append({
            "type": "trigger",
            "title": f"Workflow triggered via {rec.trigger or 'manual'}",
            "status": "success",
            "timestamp": rec.started_at.isoformat(),
            "duration_ms": 0,
            "details": {
                "trigger": rec.trigger,
                "source_connector": rec.source_connector or rec.trigger,
            },
        })

    # 2. Step traces & API calls
    steps = repo.list_step_summaries(execution_id)

    api_calls = repo.list_api_call_summaries(execution_id)
    api_by_step: dict[str, list[Any]] = {}
    for a in api_calls:
        if a.step_id:
            api_by_step.setdefault(a.step_id, []).append(a)

    if steps:
        for s in steps:
            step_events: list[dict[str, Any]] = []
            for a in api_by_step.get(s.id, []):
                step_events.append({
                    "type": "api_call",
                    "title": f"{a.http_method} {a.endpoint_url}",
                    "status": "success" if a.http_status_code and a.http_status_code < 400 else "failed",
                    "status_code": a.http_status_code,
                    "duration_ms": a.duration_ms,
                    "request_id": a.id,
                })

            events.append({
                "type": "step",
                "step_id": s.id,
                "node_id": s.node_id,
                "title": s.step_name or s.node_id,
                "node_type": s.node_type,
                "status": s.status,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
                "duration_ms": s.duration_ms,
                "record_counts": {
                    "in": s.input_record_count,
                    "out": s.output_record_count,
                    "created": s.created_record_count,
                    "updated": s.updated_record_count,
                    "skipped": s.skipped_record_count,
                    "failed": s.failed_record_count,
                },
                "error": {
                    "type": s.error_type,
                    "code": s.error_code,
                    "message": s.error_message,
                } if s.error_code else None,
                "api_calls": step_events,
            })
    else:
        # Fallback from trace
        trace = repo.get_trace_value(execution_id) or []
        for s in trace:
            events.append({
                "type": "step",
                "step_id": s.get("node_id"),
                "node_id": s.get("node_id"),
                "title": s.get("node_id"),
                "node_type": s.get("node_type", "node"),
                "status": "failed" if s.get("status") in ("error", "failed") else "success",
                "duration_ms": s.get("duration_ms", 0),
                "error": s.get("error") if can_edit else redact_sensitive(s.get("error")),
                "api_calls": [],
            })

    # 3. Terminal event
    events.append({
        "type": "terminal",
        "title": f"Execution {rec.status}",
        "status": rec.status,
        "timestamp": rec.finished_at.isoformat() if rec.finished_at else (rec.started_at.isoformat() if rec.started_at else None),
        "duration_ms": rec.duration_ms,
        "details": {
            "records_processed": rec.records_processed,
            "error_summary": rec.error_summary,
        },
    })

    return ok({"events": events, "status": rec.status, "duration_ms": rec.duration_ms})


@router.get("/api/executions/{execution_id}/requests")
def list_execution_requests(
    execution_id: str,
    page: int = 1,
    pageSize: int = 50,
    request_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return a lightweight page of outbound API calls for API inspector."""
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    p, size = page_params(page=page, pageSize=pageSize)
    rows, total, p = repo.list_api_requests(
        execution_id,
        page=p,
        page_size=size,
        focus_request_id=request_id,
    )

    items = [
        {
            "id": r.id,
            "execution_id": r.execution_id,
            "step_id": r.step_id,
            "node_id": r.node_id,
            "connector_name": r.connector_name,
            "operation": r.operation,
            "http_method": r.http_method,
            "endpoint_url": r.endpoint_url,
            "http_status_code": r.http_status_code,
            "duration_ms": r.duration_ms,
            "error_message": r.error_message,
            "is_truncated": r.is_truncated,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return ok(items, {"page": p, "pageSize": size, "total": total})


@router.get("/api/executions/{execution_id}/transactions")
def list_execution_transactions(
    execution_id: str,
    page: int = 1,
    pageSize: int = 50,
    search: str | None = None,
    node_id: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Item-level transaction list for one execution.

    For connector/API nodes each outbound request is a transaction; this is
    the middle page between the executions list and a request/response detail.
    """
    repo = ExecutionRepository(db)
    rec = repo.get_with_workflow_data(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    page, size = page_params(page=page, pageSize=pageSize)
    filters = [ApiRequestTelemetry.execution_id == execution_id]
    if node_id:
        filters.append(ApiRequestTelemetry.node_id == node_id)
    if search and search.strip():
        term = f"%{search.strip()}%"
        filters.append(or_(
            ApiRequestTelemetry.endpoint_url.ilike(term),
            ApiRequestTelemetry.operation.ilike(term),
            ApiRequestTelemetry.connector_name.ilike(term),
            ApiRequestTelemetry.node_id.ilike(term),
        ))

    total = db.scalar(
        select(func.count())
        .select_from(ApiRequestTelemetry)
        .where(*filters)
    ) or 0

    rows = db.execute(
        select(
            ApiRequestTelemetry.id,
            ApiRequestTelemetry.step_id,
            ApiRequestTelemetry.node_id,
            ApiRequestTelemetry.connector_name,
            ApiRequestTelemetry.operation,
            ApiRequestTelemetry.http_method,
            ApiRequestTelemetry.endpoint_url,
            ApiRequestTelemetry.http_status_code,
            ApiRequestTelemetry.duration_ms,
            ApiRequestTelemetry.error_message,
            ApiRequestTelemetry.created_at,
        )
        .where(*filters)
        .order_by(ApiRequestTelemetry.created_at.asc(), ApiRequestTelemetry.id.asc())
        .offset((page - 1) * size)
        .limit(size)
    ).all()

    step_ids = {row.step_id for row in rows if row.step_id}
    step_status = {}
    if step_ids:
        for step_id, step_state in db.execute(
            select(ExecutionStep.id, ExecutionStep.status).where(ExecutionStep.id.in_(step_ids))
        ).all():
            step_status[step_id] = step_state

    nodes = {
        n.get("id"): n
        for n in ((rec.workflow_data or {}).get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }

    items = []
    offset = (page - 1) * size
    for index, row in enumerate(rows):
        node_snapshot = nodes.get(row.node_id) or {}
        node_name = (
            node_snapshot.get("name")
            or (node_snapshot.get("settings") or {}).get("label")
            or row.node_id
        )
        request_failed = bool(row.error_message) or (
            row.http_status_code is not None and row.http_status_code >= 400
        )
        if step_status.get(row.step_id) in ("failed", "error"):
            request_failed = True
        items.append({
            "id": row.id,
            "transaction_number": offset + index + 1,
            "step_id": row.step_id,
            "node_id": row.node_id,
            "node_name": node_name,
            "node_type": node_snapshot.get("type"),
            "connector_name": row.connector_name,
            "operation": row.operation,
            "http_method": row.http_method,
            "endpoint_url": row.endpoint_url,
            "http_status_code": row.http_status_code,
            "duration_ms": row.duration_ms,
            "error_message": row.error_message,
            "status": "failed" if request_failed else "success",
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })

    node_count_rows = db.execute(
        select(ApiRequestTelemetry.node_id, func.count(ApiRequestTelemetry.id))
        .where(ApiRequestTelemetry.execution_id == execution_id)
        .group_by(ApiRequestTelemetry.node_id)
        .order_by(func.count(ApiRequestTelemetry.id).desc(), ApiRequestTelemetry.node_id.asc())
    ).all()
    node_options = []
    for nid, count in node_count_rows:
        node_snapshot = nodes.get(nid) or {}
        node_options.append({
            "node_id": nid,
            "node_name": (
                node_snapshot.get("name")
                or (node_snapshot.get("settings") or {}).get("label")
                or nid
            ),
            "node_type": node_snapshot.get("type"),
            "count": int(count),
        })

    return ok(items, {
        "page": page,
        "pageSize": size,
        "total": total,
        "nodes": node_options,
        "execution": {
            "id": rec.id,
            "workflow_id": rec.workflow_id,
            "status": rec.status,
            "trigger": rec.trigger,
            "started_at": rec.started_at.isoformat() if rec.started_at else None,
            "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
            "duration_ms": rec.duration_ms,
        },
    })


@router.get("/api/executions/{execution_id}/requests/{request_id}")
def get_execution_request_detail(
    execution_id: str,
    request_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Lazy-load full payload and headers for one specific API call."""
    repo = ExecutionRepository(db)
    rec = repo.get_with_workflow_data(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    # Full payloads/query params can contain credentials or tokens echoed by
    # the upstream API. The list view stays available to view shares, but the
    # raw capture is an editor-only surface.
    if not _can_edit_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    req = repo.get_api_request(execution_id, request_id)
    if req is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "API request telemetry record not found.")

    nodes = {
        n.get("id"): n
        for n in ((rec.workflow_data or {}).get("nodes") or [])
        if isinstance(n, dict) and n.get("id")
    }
    node_snapshot = nodes.get(req.node_id) or {}
    node_name = (
        node_snapshot.get("name")
        or (node_snapshot.get("settings") or {}).get("label")
        or req.node_id
    )
    step_status = (
        db.scalar(
            select(ExecutionStep.status).where(ExecutionStep.id == req.step_id)
        )
        if req.step_id
        else None
    )

    return ok({
        "id": req.id,
        "execution_id": req.execution_id,
        "step_id": req.step_id,
        "node_id": req.node_id,
        "node_name": node_name,
        "node_type": node_snapshot.get("type"),
        "step_status": step_status,
        "execution": {
            "id": rec.id,
            "workflow_id": rec.workflow_id,
            "status": rec.status,
            "trigger": rec.trigger,
            "started_at": rec.started_at.isoformat() if rec.started_at else None,
            "finished_at": rec.finished_at.isoformat() if rec.finished_at else None,
            "duration_ms": rec.duration_ms,
        },
        "connector_name": req.connector_name,
        "operation": req.operation,
        "http_method": req.http_method,
        "endpoint_url": req.endpoint_url,
        "query_params": req.query_params,
        "request_headers": req.request_headers,
        "request_payload": req.request_payload,
        "http_status_code": req.http_status_code,
        "response_headers": req.response_headers,
        "response_payload": req.response_payload,
        "duration_ms": req.duration_ms,
        "error_message": req.error_message,
        "is_truncated": req.is_truncated,
        "correlation_id": req.correlation_id,
        "created_at": req.created_at.isoformat() if req.created_at else None,
    })


@router.get("/api/executions/{execution_id}/retries")
def get_execution_retries(
    execution_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return historical retry attempts linked to this execution."""
    repo = ExecutionRepository(db)
    rec = repo.get_core(execution_id)
    if rec is None or not _can_view_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    rows = repo.list_retries(execution_id)

    items = [
        {
            "id": r.id,
            "execution_id": r.retry_execution_id,
            "original_execution_id": r.original_execution_id,
            "retry_execution_id": r.retry_execution_id,
            "attempt_number": r.attempt_number,
            "retry_reason": r.retry_reason,
            "failed_step_id": r.failed_step_id,
            "retry_trigger": r.retry_trigger,
            "triggered_by": r.initiated_by_user_id or r.retry_trigger,
            "initiated_by_user_id": r.initiated_by_user_id,
            "retry_policy": r.retry_policy,
            "status": r.status,
            "created_at": r.created_at.isoformat() if r.created_at else None,
        }
        for r in rows
    ]
    return ok(items)


@router.post("/api/executions/{execution_id}/retry", status_code=status.HTTP_202_ACCEPTED)
async def retry_execution(
    execution_id: str,
    body: RetryRequest | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Re-run snapshotted workflow version with retry tracking and idempotency."""
    rec = db.get(Execution, execution_id)
    if rec is None or not _can_edit_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")

    try:
        outcome = ExecutionService(
            db,
            ensure_consumer=ensure_embedded_consumer,
        ).retry_execution(
            rec,
            user_id=user.id,
            workspace_id=workflow_workspace(db, rec.workflow_id),
            node_id=(body.node_id if body is not None else None) or None,
            reason=body.reason if body is not None else None,
            idempotency_key=body.idempotency_key if body is not None else None,
        )
    except ExecutionServiceError as exc:
        raise HTTPException(exc.http_status, detail=exc.message) from exc

    if outcome.idempotent_replay:
        return ok({
            "execution_id": outcome.execution_id,
            "idempotent_replay": True,
        })
    return ok({
        "execution_id": outcome.execution_id,
        "attempt_number": outcome.attempt_number,
    })



@router.post("/api/executions/{execution_id}/cancel")
def cancel_execution(execution_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    rec = db.get(Execution, execution_id)
    if rec is None or not _can_edit_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    if rec.trigger == "sub_workflow":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Sub-execution must be cancelled through its parent execution.",
        )
    try:
        resulting_status = ExecutionService(db).cancel(rec, user_id=user.id)
    except ExecutionServiceError as exc:
        raise HTTPException(
            exc.http_status,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ok({"id": execution_id, "status": resulting_status})


@router.post("/api/executions/{execution_id}/resume")
def resume_execution(
    execution_id: str,
    body: ResumeRequest | None = None,
    approved: bool | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Resume a paused execution with an approve/reject decision or after authentication reconnect."""
    approved = approved if approved is not None else (body.approved if body is not None else True)
    rec = db.get(Execution, execution_id)
    if rec is None or not _can_edit_execution(db, rec, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
    if rec.trigger == "sub_workflow":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Sub-execution must be resumed through its parent execution.",
        )

    workspace_id = workflow_workspace(db, rec.workflow_id)
    try:
        resulting_status = ExecutionService(db).resume(
            rec,
            user_id=user.id,
            approved=approved,
            workspace_id=workspace_id,
        )
    except ExecutionServiceError as exc:
        raise HTTPException(
            exc.http_status,
            detail={"code": exc.code, "message": exc.message},
        ) from exc
    return ok({"id": execution_id, "status": resulting_status})


class RunNodeRequest(BaseModel):
    """Execute a single node with seeded upstream data (standalone or referencing prior run)."""
    node_id: str
    source_execution_id: str | None = None


class RunToNodeRequest(BaseModel):
    """Execute all nodes up to (and including) a specific node."""
    node_id: str


_RUN_SOURCE_SCAN_LIMIT = 25


def _node_output_has_data(value: Any) -> bool:
    """Best-effort check that a persisted node output contains real items.

    Node outputs are branch maps (``{"main": [...]}``). Replayed run-node
    executions also carry empty placeholders for nodes that were never
    produced (``{"main": []}`` or ``{"main": [{}]}``); those must not make a
    source execution look complete.
    """
    if value is None:
        return False
    if isinstance(value, dict):
        if value.get("_spilled_to_object_store"):
            return True
        if not value:
            return False
        return any(_node_output_has_data(item) for item in value.values())
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, dict):
                if item:
                    return True
            elif item not in (None, ""):
                return True
        return False
    return True


def _execution_started_ts(row: Any) -> float:
    started = getattr(row, "started_at", None)
    if started is None:
        return 0.0
    if started.tzinfo is None:
        started = started.replace(tzinfo=UTC)
    return started.timestamp()


def _select_run_source(
    db: Session,
    *,
    workflow_id: str,
    workflow_data: dict,
    node_id: str,
    requested_id: str | None,
    workflow_version: int,
) -> Any:
    """Pick the most complete recent execution to seed a single-node run.

    The UI may pass the execution it is currently viewing, but that can be a
    previous run-node execution with only part of the graph populated. Prefer
    the newest execution that has real output for the target's ancestors so
    Execute Step reuses previous data instead of sending empty placeholders.
    """
    connections = (workflow_data or {}).get("connections") or []
    ancestors = ancestor_ids(connections, node_id)
    all_nodes = {
        str(node.get("id"))
        for node in (workflow_data or {}).get("nodes", [])
        if node.get("id")
    }
    parents = {
        str(conn.get("source"))
        for conn in connections
        if conn.get("target") == node_id and conn.get("source")
    }

    rows = list(
        db.execute(
            select(
                Execution.id,
                Execution.trigger_data,
                Execution.node_statuses,
                Execution.workflow_version,
                Execution.started_at,
            )
            .where(Execution.workflow_id == workflow_id)
            .order_by(Execution.started_at.desc(), Execution.id.desc())
            .limit(_RUN_SOURCE_SCAN_LIMIT)
        ).all()
    )
    if requested_id and all(row.id != requested_id for row in rows):
        requested = db.execute(
            select(
                Execution.id,
                Execution.trigger_data,
                Execution.node_statuses,
                Execution.workflow_version,
                Execution.started_at,
            ).where(
                Execution.id == requested_id,
                Execution.workflow_id == workflow_id,
            )
        ).first()
        if requested is not None:
            rows.append(requested)
    if not rows:
        return None

    score_nodes = ancestors | parents
    if not score_nodes:
        # A trigger/root node has no upstream data to replay; reuse the
        # requested execution when possible, otherwise the newest one.
        return next(
            (row for row in rows if row.id == requested_id),
            rows[0],
        )

    # Step rows are already capped by the executor and are much smaller than
    # the full results envelope. Use them to score completeness; only fall
    # back to the compact results for executions with no step telemetry.
    step_rows = db.execute(
        select(
            ExecutionStep.execution_id,
            ExecutionStep.node_id,
            ExecutionStep.outputs,
        ).where(
            ExecutionStep.execution_id.in_([row.id for row in rows]),
            ExecutionStep.node_id.in_(sorted(score_nodes)),
        )
    ).all()
    step_outputs_by_exec: dict[str, dict[str, Any]] = {}
    for step in step_rows:
        step_outputs_by_exec.setdefault(str(step.execution_id), {})[
            str(step.node_id)
        ] = step.outputs

    # Older executions may predate step telemetry. If none of the candidates
    # have step rows, inspect their compact results; otherwise cap the lazy
    # fallback so a busy workflow cannot make Execute Step read 25 payloads.
    results_fallback_limit = len(rows) if not step_outputs_by_exec else 5
    results_cache: dict[str, dict] = {}

    def outputs_for(row: Any) -> dict:
        if row.id in step_outputs_by_exec:
            row_outputs = step_outputs_by_exec[row.id]
            return {node_id: row_outputs.get(node_id) for node_id in score_nodes}
        if row.id not in results_cache:
            if len(results_cache) >= results_fallback_limit:
                return {}
            results = db.execute(
                select(Execution.results).where(Execution.id == row.id)
            ).scalar_one_or_none()
            outputs = results.get("outputs") if isinstance(results, dict) else None
            results_cache[row.id] = outputs if isinstance(outputs, dict) else {}
        return results_cache[row.id]

    def has_data(row: Any, ancestor: str) -> bool:
        return _node_output_has_data(outputs_for(row).get(ancestor))

    def rank(row: Any) -> tuple:
        parent_ok = all(has_data(row, parent) for parent in parents)
        ancestor_hits = sum(1 for ancestor in ancestors if has_data(row, ancestor))
        complete = parent_ok and ancestor_hits == len(ancestors)
        requested_complete = bool(requested_id and row.id == requested_id and complete)
        statuses = row.node_statuses if isinstance(row.node_statuses, dict) else {}
        full_run = bool(all_nodes) and all(node in statuses for node in all_nodes)
        return (
            1 if complete else 0,
            1 if parent_ok else 0,
            1 if row.workflow_version == workflow_version else 0,
            1 if full_run else 0,
            ancestor_hits,
            1 if requested_complete else 0,
            _execution_started_ts(row),
            row.id,
        )

    selected = max(rows, key=rank)
    logger.info(
        "run-node source selected workflow=%s node=%s requested=%s selected=%s "
        "parents=%s ancestors=%s",
        workflow_id,
        node_id,
        requested_id or "-",
        selected.id,
        len(parents),
        len(ancestors),
    )
    return selected


@router.get("/api/workflows/{workflow_id}/step-data")
def get_workflow_step_data(
    workflow_id: str,
    node_id: str | None = None,
    limit: int = 10,
    request_limit: int = 10,
    offset: int = 0,
    execution_id: str | None = None,
    include_payload: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Node-level Step Data for the canvas inspector.

    Without ``node_id``: return ``{node_id: run_count}`` so the UI only shows
    the Step Data button for nodes that actually have stored runs.

    With ``node_id``: return the most recent runs (default/max 10) for that
    node, including the step's input/output payloads and the captured
    outbound request/response pairs.
    """
    # Step Data exposes raw inputs/outputs and captured requests, so it is an
    # editor-only surface (same policy as the node editor's output panel).
    workflow_record = get_workflow(db, workflow_id, user, require_edit=True)
    limit = max(1, min(limit, 10))
    request_limit = max(1, min(request_limit, 500))
    offset = max(0, offset)
    detail_execution_id = execution_id

    if node_id is None:
        rows = db.execute(
            select(
                ExecutionStep.node_id,
                func.count(func.distinct(ExecutionStep.execution_id)),
            )
            .join(Execution, Execution.id == ExecutionStep.execution_id)
            .where(
                Execution.workflow_id == workflow_id,
                ExecutionStep.status != "skipped",
            )
            .group_by(ExecutionStep.node_id)
        ).all()
        counts = {nid: int(count) for nid, count in rows if nid}
        # Include steps that are already streaming from a running execution so
        # the Step Data button appears before the workflow reaches terminal.
        running_ids = db.scalars(
            select(Execution.id)
            .where(
                Execution.workflow_id == workflow_id,
                Execution.status.in_(("queued", "running", "cancelling")),
            )
            .order_by(Execution.started_at.desc(), Execution.id.desc())
            .limit(3)
        ).all()
        for running_id in running_ids:
            live_trace, _ = _live_progress_from_events(db, running_id)
            for step in live_trace:
                nid = step.get("node_id")
                if nid and step.get("status") != "skipped":
                    counts[nid] = counts.get(nid, 0) + 1
        return ok({"nodes": counts})

    workflow_data = getattr(workflow_record, "data", None) or {}
    workflow_nodes = (
        workflow_data.get("nodes", [])
        if isinstance(workflow_data, dict)
        else []
    )
    node_type = next(
        (
            str(node.get("type"))
            for node in workflow_nodes
            if isinstance(node, dict) and node.get("id") == node_id
        ),
        "",
    )
    is_loop_node = node_type in ("loop", "loop_over_items")
    # A loop node's per-iteration items live inside its step output; load them
    # even for the metadata-only list so the inspector can split them into
    # individual transactions.
    load_payloads = include_payload or is_loop_node

    def safe(value: Any) -> Any:
        if value is None:
            return None
        # Step Data is a preview surface, but ordinary result sets (e.g. a
        # 972-record Salesforce query) should remain complete. Oversized
        # loop payloads fall back to first-5 / last-3.
        return preview_with_budget(value)

    def paged_meta(total: int, page_limit: int) -> dict[str, Any]:
        return {
            "total": total,
            "offset": offset,
            "limit": page_limit,
            "has_more": offset + page_limit < total,
        }

    def serialize_request(request_row: ApiRequestTelemetry) -> dict[str, Any]:
        return {
            "id": request_row.id,
            "http_method": request_row.http_method,
            "endpoint_url": request_row.endpoint_url,
            "http_status_code": request_row.http_status_code,
            "request_headers": safe(request_row.request_headers),
            "request_payload": safe(request_row.request_payload),
            "response_headers": safe(request_row.response_headers),
            "response_payload": safe(request_row.response_payload),
            "duration_ms": request_row.duration_ms,
            "error_message": request_row.error_message,
            "is_truncated": request_row.is_truncated,
            "created_at": request_row.created_at.isoformat() if request_row.created_at else None,
        }

    def live_runs() -> list[dict[str, Any]]:
        """Stream the newest step for this node from running executions.

        ``execution_steps`` rows are only written when the run finalizes, so
        without this the Step Data inspector stays empty until the whole
        workflow finishes. Live events carry the same step payload the
        executor publishes on the canvas.
        """
        running_q = select(Execution.id, Execution.status, Execution.started_at).where(
            Execution.workflow_id == workflow_id,
            Execution.status.in_(("queued", "running", "cancelling")),
        )
        if detail_execution_id:
            running_q = running_q.where(Execution.id == detail_execution_id)
        running = db.execute(
            running_q
            .order_by(Execution.started_at.desc(), Execution.id.desc())
            .limit(3)
        ).all()
        out: list[dict[str, Any]] = []
        for execution_row in running:
            live_trace, _ = _live_progress_from_events(db, execution_row.id)
            steps = [
                step for step in live_trace
                if step.get("node_id") == node_id and step.get("status") != "skipped"
            ]
            if not steps:
                continue
            step = steps[-1]
            step_id = str(step.get("step_id") or f"live:{execution_row.id}:{node_id}")
            requests = list(
                db.scalars(
                    select(ApiRequestTelemetry)
                    .where(
                        ApiRequestTelemetry.execution_id == execution_row.id,
                        ApiRequestTelemetry.node_id == node_id,
                    )
                    .order_by(ApiRequestTelemetry.created_at.asc())
                    .limit(10)
                ).all()
            )
            step_error = step.get("error") if isinstance(step.get("error"), dict) else None
            out.append({
                "id": step_id,
                "execution_id": execution_row.id,
                "status": "running",
                "started_at": (
                    step.get("started_at")
                    or (
                        execution_row.started_at.isoformat()
                        if execution_row.started_at
                        else None
                    )
                ),
                "finished_at": None,
                "duration_ms": step.get("duration_ms"),
                "trigger": "manual",
                "workflow_version": None,
                "request_count": len(requests),
                "live": True,
                "payload_loaded": True,
                "step": {
                    "id": step_id,
                    "node_type": step.get("node_type"),
                    "step_name": node_id,
                    "status": step.get("status") or "running",
                    "started_at": step.get("started_at"),
                    "completed_at": None,
                    "duration_ms": step.get("duration_ms"),
                    "inputs": safe(step.get("inputs")),
                    "outputs": safe(step.get("outputs")),
                    "error": safe(step.get("error")),
                    "error_message": (
                        (step_error or {}).get("message") if step_error else None
                    ),
                },
                "requests": [serialize_request(row) for row in requests],
            })
        return out

    # For API-backed nodes the meaningful "transaction" is the outbound
    # request, not the workflow execution. A loop can issue hundreds of
    # requests in one execution, so flatten those into individual rows.
    # HTTP/connector telemetry has historically used either the node id
    # (`http_request_1`) or the node type (`http_request`). Match both so the
    # request transactions are not silently replaced by one step row.
    request_node_ids = {node_id}
    if node_type:
        request_node_ids.add(node_type)
    request_conditions = [
        Execution.workflow_id == workflow_id,
        ApiRequestTelemetry.node_id.in_(sorted(request_node_ids)),
    ]
    if detail_execution_id:
        request_conditions.append(Execution.id == detail_execution_id)
    request_total = (
        db.scalar(
            select(func.count(ApiRequestTelemetry.id))
            .join(Execution, Execution.id == ApiRequestTelemetry.execution_id)
            .where(*request_conditions)
        )
        or 0
    )
    request_transactions = []
    if request_total:
        request_q = (
            select(
                ApiRequestTelemetry,
                Execution.started_at.label("exec_started_at"),
                Execution.finished_at.label("exec_finished_at"),
                Execution.duration_ms.label("exec_duration_ms"),
                Execution.status.label("exec_status"),
            )
            .join(Execution, Execution.id == ApiRequestTelemetry.execution_id)
            .where(*request_conditions)
        )
        request_transactions = db.execute(
            request_q.order_by(ApiRequestTelemetry.created_at.desc())
            .offset(offset)
            .limit(request_limit)
        ).all()

    if request_total:
        request_step_ids = {
            row[0].step_id for row in request_transactions if row[0].step_id
        }
        request_steps: dict[str, ExecutionStep] = {}
        if request_step_ids:
            for step in db.scalars(
                select(ExecutionStep).where(ExecutionStep.id.in_(request_step_ids))
            ).all():
                request_steps[step.id] = step

        runs: list[dict[str, Any]] = []
        for request_row, exec_started, exec_finished, exec_duration, exec_status in request_transactions:
            step_row = request_steps.get(request_row.step_id) if request_row.step_id else None
            status = step_row.status if step_row is not None else exec_status
            if status not in ("failed", "error", "skipped"):
                status = (
                    "success"
                    if request_row.error_message is None
                    and (request_row.http_status_code is None or request_row.http_status_code < 400)
                    else "failed"
                )
            runs.append({
                "id": request_row.id,
                "execution_id": request_row.execution_id,
                "status": status,
                "started_at": (
                    request_row.created_at.isoformat()
                    if request_row.created_at
                    else (exec_started.isoformat() if exec_started else None)
                ),
                "finished_at": exec_finished.isoformat() if exec_finished else None,
                "duration_ms": request_row.duration_ms,
                "request_count": 1,
                "payload_loaded": True,
                "request_id": request_row.id,
                "step": {
                    "id": step_row.id,
                    "node_type": step_row.node_type,
                    "step_name": step_row.step_name,
                    "status": status,
                    "started_at": step_row.started_at.isoformat() if step_row.started_at else None,
                    "completed_at": step_row.completed_at.isoformat() if step_row.completed_at else None,
                    "duration_ms": step_row.duration_ms,
                    "input_record_count": step_row.input_record_count,
                    "output_record_count": step_row.output_record_count,
                    "created_record_count": step_row.created_record_count,
                    "updated_record_count": step_row.updated_record_count,
                    "skipped_record_count": step_row.skipped_record_count,
                    "failed_record_count": step_row.failed_record_count,
                    "inputs": safe(step_row.inputs),
                    "outputs": safe(step_row.outputs),
                    "error": safe(step_row.error_details),
                    "error_message": step_row.error_message,
                } if step_row is not None else None,
                "requests": [serialize_request(request_row)],
            })
        if offset == 0:
            runs = live_runs() + runs
        return ok(
            {"node_id": node_id, "runs": runs},
            paged_meta(request_total, request_limit),
        )

    # Resolve the run list first, before touching payload columns: a single
    # loop execution can have hundreds of per-item step rows, and joining the
    # full Execution blob for each one is both slow and memory-hungry.
    execution_conditions = [
        Execution.workflow_id == workflow_id,
        ExecutionStep.node_id == node_id,
        ExecutionStep.status != "skipped",
    ]
    if detail_execution_id:
        execution_conditions.append(Execution.id == detail_execution_id)
    execution_total = (
        db.scalar(
            select(func.count(func.distinct(Execution.id)))
            .join(ExecutionStep, ExecutionStep.execution_id == Execution.id)
            .where(*execution_conditions)
        )
        or 0
    )
    recent_q = (
        select(Execution.id)
        .join(ExecutionStep, ExecutionStep.execution_id == Execution.id)
        .where(*execution_conditions)
    )
    recent_execution_ids = list(
        db.scalars(
            recent_q
            .group_by(Execution.id, Execution.started_at)
            .order_by(Execution.started_at.desc(), Execution.id.desc())
            # Paging is applied to the flattened transaction rows below, so
            # the recent-execution window always starts at the newest runs.
            .offset(0)
            .limit(limit)
        ).all()
    )
    if not recent_execution_ids:
        live = live_runs() if offset == 0 else []
        return ok(
            {"node_id": node_id, "runs": live},
            paged_meta(execution_total, limit),
        )

    execution_rows = {
        row.id: row
        for row in db.execute(
            select(
                Execution.id,
                Execution.status,
                Execution.started_at,
                Execution.finished_at,
                Execution.duration_ms,
                Execution.trigger,
                Execution.workflow_version,
            ).where(Execution.id.in_(recent_execution_ids))
        ).all()
    }

    # Walk the rows for the recent executions to decide whether this node
    # produced per-item traces ("Record i/N" metadata written by the executor).
    # Plain nodes keep one transaction per execution (latest attempt), while
    # per-item nodes expose every processed record as its own transaction.
    step_meta_rows = db.execute(
        select(
            ExecutionStep.id,
            ExecutionStep.execution_id,
            ExecutionStep.sequence_number,
            ExecutionStep.error_details,
        )
        .where(
            ExecutionStep.execution_id.in_(recent_execution_ids),
            ExecutionStep.node_id == node_id,
            ExecutionStep.status != "skipped",
        )
        .order_by(ExecutionStep.execution_id.asc(), ExecutionStep.sequence_number.asc())
    ).all()
    rows_by_execution: dict[str, list[Any]] = {}
    for meta_row in step_meta_rows:
        rows_by_execution.setdefault(meta_row.execution_id, []).append(meta_row)

    def _is_record_trace(row: Any) -> bool:
        details = row.error_details if isinstance(row.error_details, dict) else {}
        note = str(details.get("note") or "")
        return note.startswith("Record ")

    itemized_by_execution: dict[str, bool] = {
        execution_id: any(_is_record_trace(row) for row in rows)
        for execution_id, rows in rows_by_execution.items()
    }
    any_itemized = any(itemized_by_execution.values())

    selected_step_ids: list[str] = []
    for execution_id in recent_execution_ids:
        rows = rows_by_execution.get(execution_id, [])
        if not rows:
            continue
        if itemized_by_execution.get(execution_id) and not is_loop_node:
            selected_step_ids.extend(row.id for row in rows)
        else:
            selected_step_ids.append(rows[-1].id)

    entry_total = len(selected_step_ids)
    expanded_node = is_loop_node or node_type == "if_condition"
    page_step_ids = (
        selected_step_ids
        if expanded_node
        else selected_step_ids[offset:offset + request_limit]
    )
    # Per-item transactions arrive with their payload in one request so the
    # modal never has to fetch 1,051 individual rows one at a time.
    effective_load_payloads = load_payloads or any_itemized

    step_columns: list[Any] = [
        ExecutionStep.execution_id,
        ExecutionStep.id,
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
        ExecutionStep.error_message,
        ExecutionStep.sequence_number,
    ]
    if effective_load_payloads:
        step_columns.extend([
            ExecutionStep.inputs,
            ExecutionStep.outputs,
            ExecutionStep.error_details,
        ])
    step_rows_by_id: dict[str, Any] = {}
    if page_step_ids:
        step_rows = db.execute(
            select(*step_columns).where(ExecutionStep.id.in_(page_step_ids))
        ).all()
        step_rows_by_id = {row.id: row for row in step_rows}

    request_counts = {
        execution_id: int(count)
        for execution_id, count in db.execute(
            select(ApiRequestTelemetry.execution_id, func.count(ApiRequestTelemetry.id))
            .where(
                ApiRequestTelemetry.execution_id.in_(recent_execution_ids),
                ApiRequestTelemetry.node_id == node_id,
            )
            .group_by(ApiRequestTelemetry.execution_id)
        ).all()
    }

    # Cap requests per run: a loop can capture hundreds. The modal shows the
    # first ten and links to Executions for the complete request history.
    requests_by_execution: dict[str, list[ApiRequestTelemetry]] = {
        exec_id: [] for exec_id in recent_execution_ids
    }
    if load_payloads:
        for execution_id in recent_execution_ids:
            requests_by_execution[execution_id] = list(
                db.scalars(
                    select(ApiRequestTelemetry)
                    .where(
                        ApiRequestTelemetry.execution_id == execution_id,
                        ApiRequestTelemetry.node_id == node_id,
                    )
                    .order_by(ApiRequestTelemetry.created_at.asc())
                    .limit(10)
                ).all()
            )

    runs: list[dict[str, Any]] = []
    for step_id in page_step_ids:
        step_row = step_rows_by_id.get(step_id)
        if step_row is None:
            continue
        execution_id = str(step_row.execution_id or "")
        execution_row = execution_rows.get(execution_id)
        if execution_row is None:
            continue
        runs.append({
            "id": step_row.id,
            "execution_id": execution_row.id,
            "status": execution_row.status,
            "started_at": execution_row.started_at.isoformat() if execution_row.started_at else None,
            "finished_at": execution_row.finished_at.isoformat() if execution_row.finished_at else None,
            "duration_ms": execution_row.duration_ms,
            "trigger": execution_row.trigger,
            "workflow_version": execution_row.workflow_version,
            "request_count": request_counts.get(execution_id, 0),
            "payload_loaded": effective_load_payloads,
            "step": {
                "id": step_row.id,
                "node_type": step_row.node_type,
                "step_name": step_row.step_name,
                "status": step_row.status,
                "started_at": step_row.started_at.isoformat() if step_row.started_at else None,
                "completed_at": step_row.completed_at.isoformat() if step_row.completed_at else None,
                "duration_ms": step_row.duration_ms,
                "input_record_count": step_row.input_record_count,
                "output_record_count": step_row.output_record_count,
                "created_record_count": step_row.created_record_count,
                "updated_record_count": step_row.updated_record_count,
                "skipped_record_count": step_row.skipped_record_count,
                "failed_record_count": step_row.failed_record_count,
                "inputs": safe(getattr(step_row, "inputs", None)),
                "outputs": safe(getattr(step_row, "outputs", None)),
                "error": safe(getattr(step_row, "error_details", None)),
                "error_message": step_row.error_message,
            },
            "requests": [
                serialize_request(request_row)
                for request_row in requests_by_execution.get(execution_id, [])
            ],
        })

    if node_type == "if_condition" and runs:
        # Conditional nodes evaluate the incoming batch in one executor step.
        # Expand the full branch outputs so the inspector can page through
        # every evaluated record with its true/false branch.
        newest_execution_id = runs[0].get("execution_id")
        if newest_execution_id:
            found_output, node_output = ExecutionRepository(db).get_node_output(
                newest_execution_id, node_id
            )
            if found_output and node_output is not None:
                from app.orchestration.run_coordinator import _hydrate_spilled_outputs

                hydrated = _hydrate_spilled_outputs(
                    newest_execution_id, {node_id: node_output}
                ).get(node_id)
                branch_items: list[tuple[str, Any]] = []
                if isinstance(hydrated, dict):
                    for branch in ("true", "false"):
                        values = hydrated.get(branch)
                        if isinstance(values, list):
                            branch_items.extend((branch, item) for item in values)
                if len(branch_items) > 1:
                    branch_total = len(branch_items)
                    base_run = runs[0]
                    base_step = dict(base_run.get("step") or {})
                    base_step_id = base_step.get("id") or base_run.get("id")
                    expanded: list[dict[str, Any]] = []
                    for index, (branch, item) in enumerate(
                        branch_items[offset:offset + request_limit]
                    ):
                        record = offset + index + 1
                        step = dict(base_step)
                        step.update({
                            "id": f"{base_step_id}:record:{record}",
                            "inputs": {"main": [item]},
                            "outputs": {branch: [item]},
                            "input_record_count": 1,
                            "output_record_count": 1,
                            "sequence_number": record,
                        })
                        expanded.append({
                            **base_run,
                            "id": f"{base_run['id']}:record:{record}",
                            "request_count": 0,
                            "payload_loaded": True,
                            "step": step,
                        })
                    return ok(
                        {"node_id": node_id, "runs": expanded},
                        paged_meta(branch_total, request_limit),
                    )

    if is_loop_node and runs:
        # The loop step row only carries a capped preview. Expand the newest
        # loop execution's full output so each iteration is a separate
        # transaction in the inspector.
        newest_execution_id = runs[0].get("execution_id")
        if newest_execution_id:
            found_output, node_output = ExecutionRepository(db).get_node_output(
                newest_execution_id, node_id
            )
            if found_output and node_output is not None:
                from app.orchestration.run_coordinator import _hydrate_spilled_outputs

                hydrated = _hydrate_spilled_outputs(
                    newest_execution_id, {node_id: node_output}
                ).get(node_id)
                items: list[Any] | None = None
                if isinstance(hydrated, dict):
                    for branch in ("loop", "main", "done"):
                        candidate = hydrated.get(branch)
                        if isinstance(candidate, list) and len(candidate) > 1:
                            items = candidate
                            break
                elif isinstance(hydrated, list) and len(hydrated) > 1:
                    items = hydrated
                if items:
                    loop_total = len(items)
                    base_run = runs[0]
                    base_step = dict(base_run.get("step") or {})
                    base_step_id = base_step.get("id") or base_run.get("id")
                    expanded: list[dict[str, Any]] = []
                    for index, item in enumerate(
                        items[offset:offset + request_limit]
                    ):
                        iteration = offset + index + 1
                        step = dict(base_step)
                        step.update({
                            "id": f"{base_step_id}:iter:{iteration}",
                            "inputs": {"main": [item]},
                            "outputs": {"main": [item]},
                            "input_record_count": 1,
                            "output_record_count": 1,
                            "sequence_number": iteration,
                        })
                        expanded.append({
                            **base_run,
                            "id": f"{base_run['id']}:iter:{iteration}",
                            "request_count": 0,
                            "payload_loaded": True,
                            "step": step,
                        })
                    # The inspector pages through the latest loop's iterations.
                    return ok(
                        {"node_id": node_id, "runs": expanded},
                        paged_meta(loop_total, request_limit),
                    )

    if offset == 0:
        runs = live_runs() + runs
    return ok(
        {"node_id": node_id, "runs": runs},
        paged_meta(entry_total, request_limit),
    )


@router.post("/api/workflows/{workflow_id}/run-node", status_code=status.HTTP_202_ACCEPTED)
async def run_single_node(
    workflow_id: str,
    body: RunNodeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Execute a single node in isolation.

    Reuses persisted upstream data from the latest (or specified) execution so
    the target node runs with real inputs. Useful for step-by-step debugging.
    """
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    workflow_nodes = {n.get("id") for n in (rec.data or {}).get("nodes", [])}
    if body.node_id not in workflow_nodes:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node '{body.node_id}'.")

    logger.info(
        "run-node requested workflow=%s node=%s user=%s source_execution=%s",
        workflow_id,
        body.node_id,
        user.id,
        body.source_execution_id or "-",
    )

    source_row = _select_run_source(
        db,
        workflow_id=workflow_id,
        workflow_data=rec.data or {},
        node_id=body.node_id,
        requested_id=body.source_execution_id,
        workflow_version=rec.version,
    )
    source_exec_id = source_row.id if source_row is not None else None
    trigger_items = (source_row.trigger_data if source_row and source_row.trigger_data else None) or [{}]

    try:
        execution_id = start_execution(
            db,
            workflow_id=workflow_id,
            user_id=user.id,
            version=rec.version,
            workflow_data=rec.data,
            trigger="manual",
            trigger_items=trigger_items,
            workspace_id=rec.workspace_id,
            extra_payload={
                "_run_node": body.node_id,
                "_source_execution": source_exec_id,
                "_single_item": not rec.active,
            },
        )
    except WorkflowValidationError as ve:
        logger.warning(
            "run-node validation failed workflow=%s node=%s issues=%s",
            workflow_id,
            body.node_id,
            ve.issues,
        )
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=ve.to_dict())
    log_event(db, EXECUTION_RUN, target_type="workflow", target_id=workflow_id, user_id=user.id,
              detail={"execution_id": execution_id, "run_node": body.node_id, "source_execution": source_exec_id})
    logger.info(
        "run-node queued workflow=%s node=%s execution=%s source_execution=%s",
        workflow_id,
        body.node_id,
        execution_id,
        source_exec_id or "-",
    )
    return ok({"execution_id": execution_id})


@router.post("/api/workflows/{workflow_id}/run-to-node", status_code=status.HTTP_202_ACCEPTED)
async def run_to_node(
    workflow_id: str,
    body: RunToNodeRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Execute all nodes up to and including the specified node.

    Downstream nodes are seeded as skipped so the engine only runs the
    chain leading to (and including) the target.
    """
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    workflow_nodes = {n.get("id") for n in (rec.data or {}).get("nodes", [])}
    if body.node_id not in workflow_nodes:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node '{body.node_id}'.")
    try:
        execution_id = start_execution(
            db,
            workflow_id=workflow_id,
            user_id=user.id,
            version=rec.version,
            workflow_data=rec.data,
            trigger="manual",
            trigger_items=[{}],
            workspace_id=rec.workspace_id,
            extra_payload={
                "_run_to_node": body.node_id,
                "_single_item": not rec.active,
            },
        )
    except WorkflowValidationError as ve:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=ve.to_dict())
    log_event(db, EXECUTION_RUN, target_type="workflow", target_id=workflow_id, user_id=user.id,
              detail={"execution_id": execution_id, "run_to_node": body.node_id})
    return ok({"execution_id": execution_id})
