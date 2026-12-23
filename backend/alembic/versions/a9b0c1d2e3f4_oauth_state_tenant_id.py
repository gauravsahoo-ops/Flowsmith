"""Store Microsoft Entra tenant override on OAuth authorization state.

Revision ID: a9b0c1d2e3f4
Revises: f2a3b4c5d6e7
Create Date: 2026-12-23 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a9b0c1d2e3f4"
down_revision: str | Sequence[str] | None = "f2a3b4c5d6e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column(bind, table: str, column: str) -> bool:
    return any(col["name"] == column for col in sa.inspect(bind).get_columns(table))


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("oauth_states"):
        return
    if not _has_column(bind, "oauth_states", "tenant_id"):
        op.add_column(
            "oauth_states",
            sa.Column("tenant_id", sa.String(length=64), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("oauth_states"):
        return
    if _has_column(bind, "oauth_states", "tenant_id"):
        op.drop_column("oauth_states", "tenant_id")
