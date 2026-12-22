"""Connector release, installation and upgrade lifecycle models.

The tables in this module implement the opt-in connector versioning system:

* ``connector_releases``     — immutable published connector versions with
  changelog/compatibility/deprecation metadata and a content digest.
* ``connector_installations`` — per-workspace active version assignment.
* ``connector_workflow_dependencies`` — indexed view of every connector pin
  used by a workflow node (also drives update detection and impact analysis).
* ``connector_user_preferences`` — per-user default version preference and
  explicit "remain on current version" deferral.
* ``connector_upgrade_requests`` — durable asynchronous upgrade state machine.
* ``connector_migration_history`` / ``connector_rollback_history`` — audit
  trail of executed migrations and recovery/rollback operations.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

_JSON = JSON().with_variant(JSONB(), "postgresql")

RELEASE_STATUS_ACTIVE = "active"
RELEASE_STATUS_DEPRECATED = "deprecated"
RELEASE_STATUS_EOL = "eol"
RELEASE_STATUS_YANKED = "yanked"
RELEASE_STATUSES = (
    RELEASE_STATUS_ACTIVE,
    RELEASE_STATUS_DEPRECATED,
    RELEASE_STATUS_EOL,
    RELEASE_STATUS_YANKED,
)

INSTALLATION_STATUS_ACTIVE = "active"
INSTALLATION_STATUS_UPGRADING = "upgrading"
INSTALLATION_STATUS_ROLLING_BACK = "rolling_back"

UPGRADE_STATUS_QUEUED = "queued"
UPGRADE_STATUS_RUNNING = "running"
UPGRADE_STATUS_COMPLETED = "completed"
UPGRADE_STATUS_FAILED = "failed"
UPGRADE_STATUS_ROLLED_BACK = "rolled_back"
UPGRADE_STATUS_CANCELLED = "cancelled"
UPGRADE_ACTIVE_STATUSES = (UPGRADE_STATUS_QUEUED, UPGRADE_STATUS_RUNNING)
UPGRADE_TERMINAL_STATUSES = (
    UPGRADE_STATUS_COMPLETED,
    UPGRADE_STATUS_FAILED,
    UPGRADE_STATUS_ROLLED_BACK,
    UPGRADE_STATUS_CANCELLED,
)


class ConnectorRelease(Base):
    """An immutable, approved connector version."""

    __tablename__ = "connector_releases"
    __table_args__ = (
        UniqueConstraint("connector_key", "version", name="uq_connector_release_key_version"),
        Index("ix_connector_releases_key_status", "connector_key", "status"),
        Index("ix_connector_releases_release_date", "release_date"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    implementation: Mapped[str] = mapped_column(
        String(16), default="builtin", server_default="builtin", nullable=False
    )
    status: Mapped[str] = mapped_column(
        String(16), default=RELEASE_STATUS_ACTIVE, server_default=RELEASE_STATUS_ACTIVE, nullable=False
    )
    definition_json: Mapped[dict] = mapped_column(_JSON, nullable=False)
    source_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    signature: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    signing_key_id: Mapped[str | None] = mapped_column(String(128), nullable=True)
    summary: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    changelog: Mapped[str] = mapped_column(Text, default="", server_default="", nullable=False)
    features_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    bug_fixes_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    security_fixes_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    breaking_changes_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    compatibility_json: Mapped[dict] = mapped_column(_JSON, default=dict, nullable=False)
    migrations_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    deprecation_json: Mapped[dict] = mapped_column(_JSON, default=dict, nullable=False)
    metadata_json: Mapped[dict] = mapped_column(_JSON, default=dict, nullable=False)
    release_date: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    published_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    deprecated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    eol_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ConnectorInstallation(Base):
    """The active connector version assigned to a workspace."""

    __tablename__ = "connector_installations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "connector_key", name="uq_connector_installation_workspace_key"),
        ForeignKeyConstraint(
            ["connector_key", "active_version"],
            ["connector_releases.connector_key", "connector_releases.version"],
            name="fk_connector_installations_active_release",
            ondelete="RESTRICT",
        ),
        Index("ix_connector_installations_org_key", "organization_id", "connector_key"),
        Index("ix_connector_installations_connector_key", "connector_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    active_version: Mapped[str] = mapped_column(String(32), nullable=False)
    previous_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    status: Mapped[str] = mapped_column(
        String(16), default=INSTALLATION_STATUS_ACTIVE,
        server_default=INSTALLATION_STATUS_ACTIVE, nullable=False,
    )
    installed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )
    last_upgraded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class ConnectorWorkflowDependency(Base):
    """Indexed connector pin for one node of one workflow."""

    __tablename__ = "connector_workflow_dependencies"
    __table_args__ = (
        UniqueConstraint("workflow_id", "node_id", name="uq_connector_dependency_workflow_node"),
        Index("ix_connector_dependencies_key_version", "connector_key", "connector_version"),
        Index("ix_connector_dependencies_workspace_key", "workspace_id", "connector_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    workflow_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workflows.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="SET NULL"), nullable=True
    )
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    node_id: Mapped[str] = mapped_column(String(128), nullable=False)
    node_type: Mapped[str] = mapped_column(String(128), nullable=False)
    connector_version: Mapped[str] = mapped_column(String(32), nullable=False)
    operation: Mapped[str | None] = mapped_column(String(128), nullable=True)
    config_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ConnectorUserPreference(Base):
    """Per-user connector version preference + update deferral.

    Workspace installations remain the shared default controlled by workspace
    editors/admins. Every workspace member can independently choose the
    default version used for *their new* workflow nodes and defer update
    notifications for their account without changing anyone else's view.
    """

    __tablename__ = "connector_user_preferences"
    __table_args__ = (
        UniqueConstraint("user_id", "workspace_id", "connector_key", name="uq_connector_user_pref"),
        Index("ix_connector_user_prefs_workspace_key", "workspace_id", "connector_key"),
        Index("ix_connector_user_prefs_user", "user_id"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    organization_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    workspace_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    preferred_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    deferred_target_version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    deferred_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ConnectorUpgradeRequest(Base):
    """Durable state machine row for an asynchronous connector upgrade."""

    __tablename__ = "connector_upgrade_requests"
    __table_args__ = (
        Index("uq_connector_upgrade_active", "active_key", unique=True),
        Index(
            "uq_connector_upgrade_idempotency",
            "installation_id", "idempotency_key", unique=True,
        ),
        Index("ix_connector_upgrades_installation_status", "installation_id", "status"),
        Index("ix_connector_upgrades_workspace_created", "workspace_id", "created_at"),
        Index("ix_connector_upgrades_status_next_attempt", "status", "next_attempt_at"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    installation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    from_version: Mapped[str] = mapped_column(String(32), nullable=False)
    to_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), default=UPGRADE_STATUS_QUEUED, server_default=UPGRADE_STATUS_QUEUED, nullable=False
    )
    current_step: Mapped[str | None] = mapped_column(String(48), nullable=True)
    progress: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    steps_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    impact_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    snapshot_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    snapshot_summary_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    staged_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    error_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    diagnostics_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    migrate_workflows: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    workflow_ids_json: Mapped[list | None] = mapped_column(_JSON, nullable=True)
    acknowledge_breaking_changes: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    active_key: Mapped[str | None] = mapped_column(String(64), nullable=True)
    requested_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3, server_default="3", nullable=False)
    timeout_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


class ConnectorMigrationHistory(Base):
    """Executed version-specific migrations (upgrade direction)."""

    __tablename__ = "connector_migration_history"
    __table_args__ = (
        Index("ix_connector_migrations_installation_created", "installation_id", "created_at"),
        Index("ix_connector_migrations_workspace_key", "workspace_id", "connector_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    upgrade_request_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("connector_upgrade_requests.id", ondelete="SET NULL"), nullable=True
    )
    installation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False
    )
    organization_id: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    from_version: Mapped[str] = mapped_column(String(32), nullable=False)
    to_version: Mapped[str] = mapped_column(String(32), nullable=False)
    direction: Mapped[str] = mapped_column(String(16), default="upgrade", nullable=False)
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    migrations_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    details_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    irreversible_actions_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    external_side_effects_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    performed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ConnectorRollbackHistory(Base):
    """Manual and automatic rollback/recovery records."""

    __tablename__ = "connector_rollback_history"
    __table_args__ = (
        Index("ix_connector_rollbacks_installation_created", "installation_id", "created_at"),
        Index("ix_connector_rollbacks_workspace_key", "workspace_id", "connector_key"),
    )

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    installation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("connector_installations.id", ondelete="CASCADE"), nullable=False
    )
    upgrade_request_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("connector_upgrade_requests.id", ondelete="SET NULL"), nullable=True
    )
    organization_id: Mapped[str] = mapped_column(String(64), nullable=False)
    workspace_id: Mapped[str] = mapped_column(String(64), nullable=False)
    connector_key: Mapped[str] = mapped_column(String(128), nullable=False)
    from_version: Mapped[str] = mapped_column(String(32), nullable=False)
    to_version: Mapped[str] = mapped_column(String(32), nullable=False)
    reason: Mapped[str] = mapped_column(String(32), default="manual", nullable=False)
    automatic: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="completed", nullable=False)
    restored_configuration: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default="false", nullable=False
    )
    restored_workflows_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    irreversible_actions_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    external_side_effects_json: Mapped[list] = mapped_column(_JSON, default=list, nullable=False)
    diagnostics_json: Mapped[dict | None] = mapped_column(_JSON, nullable=True)
    performed_by: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
