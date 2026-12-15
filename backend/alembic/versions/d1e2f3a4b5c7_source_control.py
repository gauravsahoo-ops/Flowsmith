"""Git source-control configuration.

Revision ID: d1e2f3a4b5c7
Revises: c1d2e3f4a5b7
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1e2f3a4b5c7"
down_revision: str | Sequence[str] | None = "c1d2e3f4a5b7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("source_control_configs"):
        op.create_table(
            "source_control_configs",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column(
                "workspace_id",
                sa.String(64),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
                unique=True,
            ),
            sa.Column("repo_url", sa.String(2048), nullable=False),
            sa.Column("branch", sa.String(255), nullable=False, server_default="main"),
            sa.Column("directory", sa.String(512), nullable=False, server_default="flowsmith/workflows"),
            sa.Column("token_encrypted", sa.Text(), nullable=True),
            sa.Column(
                "updated_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_source_control_configs_workspace",
            "source_control_configs",
            ["workspace_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("source_control_configs"):
        op.drop_table("source_control_configs")
