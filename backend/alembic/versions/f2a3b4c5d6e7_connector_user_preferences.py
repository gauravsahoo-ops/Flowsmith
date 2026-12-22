"""Per-user connector version preferences and deferrals.

Revision ID: f2a3b4c5d6e7
Revises: e1f2a3b4c5d6
Create Date: 2026-12-22 00:00:00.000000

Replaces the initial workspace-wide ``connector_update_decisions`` table with
``connector_user_preferences`` so every workspace member can independently
choose a default connector version for their new workflow nodes and defer
update notifications without affecting other users in the workspace.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "f2a3b4c5d6e7"
down_revision: str | Sequence[str] | None = "e1f2a3b4c5d6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("connector_update_decisions"):
        op.drop_table("connector_update_decisions")
    if not inspector.has_table("connector_user_preferences"):
        op.create_table(
            "connector_user_preferences",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("organization_id", sa.String(64), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("preferred_version", sa.String(32), nullable=True),
            sa.Column("deferred_target_version", sa.String(32), nullable=True),
            sa.Column("deferred_note", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("user_id", "workspace_id", "connector_key", name="uq_connector_user_pref"),
        )
        op.create_index(
            "ix_connector_user_prefs_workspace_key",
            "connector_user_preferences",
            ["workspace_id", "connector_key"],
        )
        op.create_index(
            "ix_connector_user_prefs_user",
            "connector_user_preferences",
            ["user_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("connector_user_preferences"):
        op.drop_table("connector_user_preferences")
    if not inspector.has_table("connector_update_decisions"):
        op.create_table(
            "connector_update_decisions",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("installation_id", sa.String(64), sa.ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("target_version", sa.String(32), nullable=False),
            sa.Column("decision", sa.String(16), nullable=False, server_default="remain"),
            sa.Column("note", sa.Text(), nullable=True),
            sa.Column("decided_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("installation_id", "target_version", name="uq_connector_update_decision"),
        )
