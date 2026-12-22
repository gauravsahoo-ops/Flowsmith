"""Connector versioning and lifecycle management schema.

Revision ID: e1f2a3b4c5d6
Revises: f1e2d3c4b5a6
Create Date: 2026-12-22 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "e1f2a3b4c5d6"
down_revision: str | Sequence[str] | None = "f1e2d3c4b5a6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(JSONB(), "postgresql")


def _json():
    return sa.JSON().with_variant(JSONB(), "postgresql")


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)

    if not inspector.has_table("connector_releases"):
        op.create_table(
            "connector_releases",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("version", sa.String(32), nullable=False),
            sa.Column("implementation", sa.String(16), nullable=False, server_default="builtin"),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("definition_json", _JSON, nullable=False),
            sa.Column("source_json", _JSON, nullable=True),
            sa.Column("content_sha256", sa.String(64), nullable=False),
            sa.Column("signature", sa.String(1024), nullable=True),
            sa.Column("signing_key_id", sa.String(128), nullable=True),
            sa.Column("summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("changelog", sa.Text(), nullable=False, server_default=""),
            sa.Column("features_json", _JSON, nullable=False),
            sa.Column("bug_fixes_json", _JSON, nullable=False),
            sa.Column("security_fixes_json", _JSON, nullable=False),
            sa.Column("breaking_changes_json", _JSON, nullable=False),
            sa.Column("compatibility_json", _JSON, nullable=False),
            sa.Column("migrations_json", _JSON, nullable=False),
            sa.Column("deprecation_json", _JSON, nullable=False),
            sa.Column("metadata_json", _JSON, nullable=False),
            sa.Column("release_date", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("published_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("deprecated_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("eol_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("connector_key", "version", name="uq_connector_release_key_version"),
        )
        op.create_index("ix_connector_releases_key_status", "connector_releases", ["connector_key", "status"])
        op.create_index("ix_connector_releases_release_date", "connector_releases", ["release_date"])

    if not inspector.has_table("connector_installations"):
        op.create_table(
            "connector_installations",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("organization_id", sa.String(64), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("active_version", sa.String(32), nullable=False),
            sa.Column("previous_version", sa.String(32), nullable=True),
            sa.Column("status", sa.String(16), nullable=False, server_default="active"),
            sa.Column("installed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("last_upgraded_at", sa.DateTime(timezone=True), nullable=True),
            sa.UniqueConstraint("workspace_id", "connector_key", name="uq_connector_installation_workspace_key"),
            sa.ForeignKeyConstraint(
                ["connector_key", "active_version"],
                ["connector_releases.connector_key", "connector_releases.version"],
                name="fk_connector_installations_active_release",
                ondelete="RESTRICT",
            ),
        )
        op.create_index("ix_connector_installations_org_key", "connector_installations", ["organization_id", "connector_key"])
        op.create_index("ix_connector_installations_connector_key", "connector_installations", ["connector_key"])

    if not inspector.has_table("connector_workflow_dependencies"):
        op.create_table(
            "connector_workflow_dependencies",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("workflow_id", sa.String(64), sa.ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False),
            sa.Column("workspace_id", sa.String(64), sa.ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("node_id", sa.String(128), nullable=False),
            sa.Column("node_type", sa.String(128), nullable=False),
            sa.Column("connector_version", sa.String(32), nullable=False),
            sa.Column("operation", sa.String(128), nullable=True),
            sa.Column("config_hash", sa.String(64), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.UniqueConstraint("workflow_id", "node_id", name="uq_connector_dependency_workflow_node"),
        )
        op.create_index(
            "ix_connector_dependencies_key_version",
            "connector_workflow_dependencies",
            ["connector_key", "connector_version"],
        )
        op.create_index(
            "ix_connector_dependencies_workspace_key",
            "connector_workflow_dependencies",
            ["workspace_id", "connector_key"],
        )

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

    if not inspector.has_table("connector_upgrade_requests"):
        op.create_table(
            "connector_upgrade_requests",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("installation_id", sa.String(64), sa.ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("workspace_id", sa.String(64), nullable=False),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("from_version", sa.String(32), nullable=False),
            sa.Column("to_version", sa.String(32), nullable=False),
            sa.Column("status", sa.String(24), nullable=False, server_default="queued"),
            sa.Column("current_step", sa.String(48), nullable=True),
            sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("steps_json", _JSON, nullable=False),
            sa.Column("impact_json", _JSON, nullable=True),
            sa.Column("snapshot_json", _JSON, nullable=True),
            sa.Column("snapshot_summary_json", _JSON, nullable=True),
            sa.Column("staged_json", _JSON, nullable=True),
            sa.Column("error_json", _JSON, nullable=True),
            sa.Column("diagnostics_json", _JSON, nullable=True),
            sa.Column("migrate_workflows", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("workflow_ids_json", _JSON, nullable=True),
            sa.Column("acknowledge_breaking_changes", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("idempotency_key", sa.String(128), nullable=True),
            sa.Column("active_key", sa.String(64), nullable=True),
            sa.Column("requested_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="3"),
            sa.Column("timeout_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("queued_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index("uq_connector_upgrade_active", "connector_upgrade_requests", ["active_key"], unique=True)
        op.create_index(
            "uq_connector_upgrade_idempotency",
            "connector_upgrade_requests",
            ["installation_id", "idempotency_key"],
            unique=True,
        )
        op.create_index(
            "ix_connector_upgrades_installation_status",
            "connector_upgrade_requests",
            ["installation_id", "status"],
        )
        op.create_index(
            "ix_connector_upgrades_workspace_created",
            "connector_upgrade_requests",
            ["workspace_id", "created_at"],
        )
        op.create_index(
            "ix_connector_upgrades_status_next_attempt",
            "connector_upgrade_requests",
            ["status", "next_attempt_at"],
        )

    if not inspector.has_table("connector_migration_history"):
        op.create_table(
            "connector_migration_history",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("upgrade_request_id", sa.String(64), sa.ForeignKey("connector_upgrade_requests.id", ondelete="SET NULL"), nullable=True),
            sa.Column("installation_id", sa.String(64), sa.ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("workspace_id", sa.String(64), nullable=False),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("from_version", sa.String(32), nullable=False),
            sa.Column("to_version", sa.String(32), nullable=False),
            sa.Column("direction", sa.String(16), nullable=False, server_default="upgrade"),
            sa.Column("status", sa.String(16), nullable=False, server_default="completed"),
            sa.Column("migrations_json", _JSON, nullable=False),
            sa.Column("summary", sa.Text(), nullable=False, server_default=""),
            sa.Column("details_json", _JSON, nullable=True),
            sa.Column("irreversible_actions_json", _JSON, nullable=False),
            sa.Column("external_side_effects_json", _JSON, nullable=False),
            sa.Column("performed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_connector_migrations_installation_created",
            "connector_migration_history",
            ["installation_id", "created_at"],
        )
        op.create_index(
            "ix_connector_migrations_workspace_key",
            "connector_migration_history",
            ["workspace_id", "connector_key"],
        )

    if not inspector.has_table("connector_rollback_history"):
        op.create_table(
            "connector_rollback_history",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column("installation_id", sa.String(64), sa.ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False),
            sa.Column("upgrade_request_id", sa.String(64), sa.ForeignKey("connector_upgrade_requests.id", ondelete="SET NULL"), nullable=True),
            sa.Column("organization_id", sa.String(64), nullable=False),
            sa.Column("workspace_id", sa.String(64), nullable=False),
            sa.Column("connector_key", sa.String(128), nullable=False),
            sa.Column("from_version", sa.String(32), nullable=False),
            sa.Column("to_version", sa.String(32), nullable=False),
            sa.Column("reason", sa.String(32), nullable=False, server_default="manual"),
            sa.Column("automatic", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("status", sa.String(16), nullable=False, server_default="completed"),
            sa.Column("restored_configuration", sa.Boolean(), nullable=False, server_default="false"),
            sa.Column("restored_workflows_json", _JSON, nullable=False),
            sa.Column("irreversible_actions_json", _JSON, nullable=False),
            sa.Column("external_side_effects_json", _JSON, nullable=False),
            sa.Column("diagnostics_json", _JSON, nullable=True),
            sa.Column("performed_by", sa.Integer(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        )
        op.create_index(
            "ix_connector_rollbacks_installation_created",
            "connector_rollback_history",
            ["installation_id", "created_at"],
        )
        op.create_index(
            "ix_connector_rollbacks_workspace_key",
            "connector_rollback_history",
            ["workspace_id", "connector_key"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for table in (
        "connector_rollback_history",
        "connector_migration_history",
        "connector_upgrade_requests",
        "connector_update_decisions",
        "connector_workflow_dependencies",
        "connector_installations",
        "connector_releases",
    ):
        if inspector.has_table(table):
            op.drop_table(table)
