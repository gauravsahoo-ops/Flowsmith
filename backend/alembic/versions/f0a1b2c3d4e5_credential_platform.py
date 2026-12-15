"""Credential health and team sharing.

Revision ID: f0a1b2c3d4e5
Revises: d6e7f8a9b0c1
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f0a1b2c3d4e5"
down_revision: str | Sequence[str] | None = "d6e7f8a9b0c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column(bind, table: str, column: str) -> bool:
    return any(col["name"] == column for col in sa.inspect(bind).get_columns(table))


def _has_table(bind, table: str) -> bool:
    return sa.inspect(bind).has_table(table)


def upgrade() -> None:
    bind = op.get_bind()

    columns = (
        ("owner_scope", sa.Column("owner_scope", sa.String(16), nullable=False, server_default="user")),
        ("workspace_id", sa.Column("workspace_id", sa.String(64), nullable=True)),
        ("last_tested_at", sa.Column("last_tested_at", sa.DateTime(timezone=True), nullable=True)),
        ("last_test_ok", sa.Column("last_test_ok", sa.Boolean(), nullable=True)),
        ("last_test_message", sa.Column("last_test_message", sa.String(500), nullable=True)),
        ("last_used_at", sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True)),
        ("updated_at", sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True)),
    )
    for name, column in columns:
        if not _has_column(bind, "credentials", name):
            op.add_column("credentials", column)

    indexes = (
        ("ix_credentials_owner_scope", "owner_scope"),
        ("ix_credentials_workspace_id", "workspace_id"),
        ("ix_credentials_last_used_at", "last_used_at"),
    )
    existing_indexes = {idx["name"] for idx in sa.inspect(bind).get_indexes("credentials")}
    for index_name, column in indexes:
        if index_name not in existing_indexes:
            op.create_index(index_name, "credentials", [column])

    if not _has_table(bind, "credential_shares"):
        op.create_table(
            "credential_shares",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column(
                "credential_id",
                sa.String(64),
                sa.ForeignKey("credentials.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "target_user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column(
                "target_workspace_id",
                sa.String(64),
                sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
                nullable=True,
            ),
            sa.Column("permission", sa.String(16), nullable=False, server_default="use"),
            sa.Column(
                "created_by",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="SET NULL"),
                nullable=True,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
        )
        op.create_index("ix_credential_shares_credential", "credential_shares", ["credential_id"])
        op.create_index("ix_credential_shares_user", "credential_shares", ["target_user_id"])
        op.create_index(
            "ix_credential_shares_workspace", "credential_shares", ["target_workspace_id"]
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "credential_shares"):
        op.drop_table("credential_shares")
    for index_name in (
        "ix_credentials_last_used_at",
        "ix_credentials_workspace_id",
        "ix_credentials_owner_scope",
    ):
        try:
            op.drop_index(index_name, table_name="credentials")
        except Exception:
            pass
    for name in ("updated_at", "last_used_at", "last_test_message", "last_test_ok", "last_tested_at", "workspace_id", "owner_scope"):
        if _has_column(bind, "credentials", name):
            op.drop_column("credentials", name)
