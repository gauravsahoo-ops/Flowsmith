"""Persistent connector version artifacts.

Each row snapshots a connector definition and, when the connector is
generated/imported, its source bundle. Generated artifacts can be
re-materialized after a process restart; built-in artifacts retain the
definition for audit and compatibility checks.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import DateTime, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import JSON

from app.db import Base


class ConnectorVersionArtifact(Base):
    __tablename__ = "connector_version_artifacts"
    __table_args__ = (
        UniqueConstraint("connector_key", "version", name="uq_connector_version_artifact"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    connector_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    implementation: Mapped[str] = mapped_column(String(16), default="builtin", nullable=False)
    definition_json: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=False
    )
    source_json: Mapped[dict | None] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
