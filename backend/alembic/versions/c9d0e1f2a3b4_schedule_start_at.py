"""Add optional start date/time for schedule triggers.

Revision ID: c9d0e1f2a3b4
Revises: a9b0c1d2e3f4
Create Date: 2026-12-24 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c9d0e1f2a3b4"
down_revision: str | Sequence[str] | None = "a9b0c1d2e3f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column(bind, table: str, column: str) -> bool:
    return any(col["name"] == column for col in sa.inspect(bind).get_columns(table))


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("schedule_triggers"):
        return
    if not _has_column(bind, "schedule_triggers", "start_at"):
        op.add_column(
            "schedule_triggers",
            sa.Column("start_at", sa.DateTime(timezone=True), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("schedule_triggers"):
        return
    if _has_column(bind, "schedule_triggers", "start_at"):
        op.drop_column("schedule_triggers", "start_at")
