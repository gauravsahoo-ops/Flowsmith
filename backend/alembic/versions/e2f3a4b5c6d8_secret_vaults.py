"""Workspace-scoped secret vaults.

Revision ID: e2f3a4b5c6d8
Revises: d1e2f3a4b5c7
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2f3a4b5c6d8"
down_revision: str | Sequence[str] | None = "d1e2f3a4b5c7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("secret_vault_configs"):
        op.create_table(
            "secret_vault_configs",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column(
                "workspace_id",
                sa.String(64),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("provider", sa.String(32), nullable=False),
            sa.Column("config_encrypted", sa.Text(), nullable=False),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("workspace_id", "provider", name="uq_secret_vault_workspace_provider"),
        )
        op.create_index("ix_secret_vault_configs_workspace", "secret_vault_configs", ["workspace_id"])


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("secret_vault_configs"):
        op.drop_table("secret_vault_configs")
