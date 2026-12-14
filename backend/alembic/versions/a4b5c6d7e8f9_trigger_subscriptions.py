"""Trigger subscription registrations.

Revision ID: a4b5c6d7e8f9
Revises: f3a4b5c6d7e9
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a4b5c6d7e8f9"
down_revision: str | Sequence[str] | None = "f3a4b5c6d7e9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table("trigger_subscriptions"):
        op.create_table(
            "trigger_subscriptions",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("workspace_id", sa.String(64), nullable=True),
            sa.Column("workflow_id", sa.String(64), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
            sa.Column("webhook_path", sa.String(255), nullable=False),
            sa.Column("provider", sa.String(32), nullable=False),
            sa.Column("resource", sa.String(1024), nullable=False),
            sa.Column("credential_id", sa.String(64), nullable=False),
            sa.Column("external_id", sa.String(255), nullable=False),
            sa.Column("channel_token_encrypted", sa.Text(), nullable=True),
            sa.Column("page_token", sa.String(512), nullable=True),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("last_renewed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("ix_trigger_subscriptions_user", "trigger_subscriptions", ["user_id"])
        op.create_index("ix_trigger_subscriptions_workspace", "trigger_subscriptions", ["workspace_id"])
        op.create_index("ix_trigger_subscriptions_workflow", "trigger_subscriptions", ["workflow_id"])
        op.create_index("ix_trigger_subscriptions_path", "trigger_subscriptions", ["webhook_path"])
        op.create_index("ix_trigger_subscriptions_external", "trigger_subscriptions", ["external_id"])
        op.create_index("ix_trigger_subscriptions_expires", "trigger_subscriptions", ["expires_at"])


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("trigger_subscriptions"):
        op.drop_table("trigger_subscriptions")
