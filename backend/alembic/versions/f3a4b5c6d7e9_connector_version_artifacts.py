"""Persistent connector version artifacts.

Revision ID: f3a4b5c6d7e9
Revises: e2f3a4b5c6d8
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "f3a4b5c6d7e9"
down_revision: str | Sequence[str] | None = "e2f3a4b5c6d8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("connector_version_artifacts"):
        op.create_table(
            "connector_version_artifacts",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("version", sa.String(32), nullable=False),
            sa.Column("implementation", sa.String(16), nullable=False, server_default="builtin"),
            sa.Column("definition_json", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
            sa.Column("source_json", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("connector_key", "version", name="uq_connector_version_artifact"),
        )
        op.create_index(
            "ix_connector_version_artifacts_key",
            "connector_version_artifacts",
            ["connector_key"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("connector_version_artifacts"):
        op.drop_table("connector_version_artifacts")
