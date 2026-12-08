"""Execution record model (spec 5: executions).

Stores a snapshot of the workflow JSON that was run, so retry re-runs
the exact saved version (spec 24.3), plus per-node outcomes.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from datetime import datetime

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base

if TYPE_CHECKING:
    from app.models import User, WorkflowRecord

class Execution(Base):
    __tablename__ = "executions"
    # Mirrors migration a1b2c3d4e5f6: covers ORDER BY started_at DESC /
    # WHERE workflow_id = :id listings and has_running_execution checks.
    __table_args__ = (
        Index("ix_executions_started", text("started_at DESC")),
        Index("ix_executions_workflow_started", "workflow_id", text("started_at DESC")),
        Index("ix_executions_wf_status", "workflow_id", "status"),
        Index("ix_executions_org_started", "organization_id", text("started_at DESC")),
        Index("ix_executions_status_started", "status", text("started_at DESC")),
        Index("ix_executions_parent", "parent_execution_id"),
        Index("ix_executions_correlation", "correlation_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(ForeignKey("workflows.id"), index=True, nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True, nullable=False)
    workflow_version: Mapped[int] = mapped_column(Integer, nullable=False)
    # JSONB on PostgreSQL (migration d4a1c7e9f3b5): containment queries and
    # a smaller on-disk representation for large workflow snapshots.
    workflow_data: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), nullable=False)
    trigger: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    trigger_data: Mapped[list | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(32), default="running", index=True, nullable=False)
    results: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Bounded copy of ``results`` (10 items per list + truncation markers)
    # for interactive detail views. The full payload can be hundreds of MB
    # for large loop/API runs, so non-full API responses read this instead.
    results_preview: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    node_statuses: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    trace: Mapped[list | None] = mapped_column(JSON, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Pause metadata for executions waiting on external input (Phase 32):
    # human approvals use {"node_id", "message", ...}; mid-loop tool approvals
    # add {"type": "tool_approval", "tool_name", "state"} where "state" is an
    # encrypted ReAct checkpoint. Public API serializers strip "state".
    pause_state: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # Multi-tenant and correlation fields (Logs & Monitoring Module)
    organization_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    workspace_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    parent_execution_id: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    queue_wait_ms: Mapped[float | None] = mapped_column(Float, nullable=True)

    # Integration metadata (Cyclr-grade tracking)
    source_connector: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    destination_connector: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    source_object: Mapped[str | None] = mapped_column(String(64), nullable=True)
    destination_object: Mapped[str | None] = mapped_column(String(64), nullable=True)
    http_method: Mapped[str | None] = mapped_column(String(16), nullable=True)
    api_endpoint: Mapped[str | None] = mapped_column(String(512), nullable=True)
    http_status_code: Mapped[int | None] = mapped_column(Integer, index=True, nullable=True)

    # Record-level statistics
    records_read: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_created: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_updated: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_failed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    records_processed: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    # Error diagnostics
    error_type: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String(64), index=True, nullable=True)
    error_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Consolidated global search text. The pg_trgm GIN index lives in
    # migration e9f0a1b2c3d4 (and db.py's dev index patch) rather than in
    # metadata so create_all() does not require the extension.
    search_text: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Declared so the unit of work orders inserts by FK dependency
    # (executions after workflows) instead of mapper-name sort order.
    workflow: Mapped["WorkflowRecord"] = relationship()
    user: Mapped["User"] = relationship()
