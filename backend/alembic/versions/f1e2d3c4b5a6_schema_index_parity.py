"""Align index names/constraints with the ORM models.

Revision ID: f1e2d3c4b5a6
Revises: a4b5c6d7e8f9
Create Date: 2026-12-15 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f1e2d3c4b5a6"
down_revision: str | Sequence[str] | None = "a4b5c6d7e8f9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _index_names(bind, table: str) -> set[str]:
    return {
        idx["name"]
        for idx in sa.inspect(bind).get_indexes(table)
        if idx.get("name")
    }


def _rename_or_create_index(
    bind, table: str, old: str, new: str, columns: list[str]
) -> None:
    names = _index_names(bind, table)
    if old in names and new not in names:
        op.execute(sa.text(f'ALTER INDEX "{old}" RENAME TO "{new}"'))
    elif old in names and new in names:
        op.drop_index(old, table_name=table)
    elif new not in names:
        op.create_index(new, table, columns)


def _reverse_rename_index(
    bind, table: str, old: str, new: str, columns: list[str]
) -> None:
    names = _index_names(bind, table)
    if new in names and old not in names:
        op.execute(sa.text(f'ALTER INDEX "{new}" RENAME TO "{old}"'))
    elif new in names and old in names:
        op.drop_index(new, table_name=table)
    elif old not in names:
        op.create_index(old, table, columns)


_RENAMES: tuple[tuple[str, str, str, list[str]], ...] = (
    (
        "connector_version_artifacts",
        "ix_connector_version_artifacts_key",
        "ix_connector_version_artifacts_connector_key",
        ["connector_key"],
    ),
    (
        "secret_vault_configs",
        "ix_secret_vault_configs_workspace",
        "ix_secret_vault_configs_workspace_id",
        ["workspace_id"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_user",
        "ix_trigger_subscriptions_user_id",
        ["user_id"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_workspace",
        "ix_trigger_subscriptions_workspace_id",
        ["workspace_id"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_workflow",
        "ix_trigger_subscriptions_workflow_id",
        ["workflow_id"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_path",
        "ix_trigger_subscriptions_webhook_path",
        ["webhook_path"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_external",
        "ix_trigger_subscriptions_external_id",
        ["external_id"],
    ),
    (
        "trigger_subscriptions",
        "ix_trigger_subscriptions_expires",
        "ix_trigger_subscriptions_expires_at",
        ["expires_at"],
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    for table, old, new, columns in _RENAMES:
        if sa.inspect(bind).has_table(table):
            _rename_or_create_index(bind, table, old, new, columns)

    if sa.inspect(bind).has_table("source_control_configs"):
        names = _index_names(bind, "source_control_configs")
        if "ix_source_control_configs_workspace" in names:
            op.drop_index(
                "ix_source_control_configs_workspace",
                table_name="source_control_configs",
            )
        op.execute(
            sa.text(
                'ALTER TABLE "source_control_configs" '
                'DROP CONSTRAINT IF EXISTS "source_control_configs_workspace_id_key"'
            )
        )
        if "ix_source_control_configs_workspace_id" not in names:
            op.create_index(
                "ix_source_control_configs_workspace_id",
                "source_control_configs",
                ["workspace_id"],
                unique=True,
            )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table("source_control_configs"):
        names = _index_names(bind, "source_control_configs")
        if "ix_source_control_configs_workspace_id" in names:
            op.drop_index(
                "ix_source_control_configs_workspace_id",
                table_name="source_control_configs",
            )
        op.execute(
            sa.text(
                'ALTER TABLE "source_control_configs" '
                'ADD CONSTRAINT "source_control_configs_workspace_id_key" '
                'UNIQUE ("workspace_id")'
            )
        )
        if "ix_source_control_configs_workspace" not in names:
            op.create_index(
                "ix_source_control_configs_workspace",
                "source_control_configs",
                ["workspace_id"],
            )

    for table, old, new, columns in _RENAMES:
        if sa.inspect(bind).has_table(table):
            _reverse_rename_index(bind, table, old, new, columns)
