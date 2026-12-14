"""End-user credential templates and per-user connections.

Revision ID: c1d2e3f4a5b7
Revises: f0a1b2c3d4e5
Create Date: 2026-12-14 00:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c1d2e3f4a5b7"
down_revision: str | Sequence[str] | None = "f0a1b2c3d4e5"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _has_column(bind, table: str, column: str) -> bool:
    return any(col["name"] == column for col in sa.inspect(bind).get_columns(table))


def _has_table(bind, table: str) -> bool:
    return sa.inspect(bind).has_table(table)


def upgrade() -> None:
    bind = op.get_bind()
    if not _has_column(bind, "credentials", "is_template"):
        op.add_column(
            "credentials",
            sa.Column("is_template", sa.Boolean(), nullable=False, server_default="false"),
        )
        op.create_index("ix_credentials_is_template", "credentials", ["is_template"])

    if not _has_column(bind, "oauth_states", "template_id"):
        op.add_column("oauth_states", sa.Column("template_id", sa.String(64), nullable=True))

    if not _has_table(bind, "credential_user_connections"):
        op.create_table(
            "credential_user_connections",
            sa.Column("id", sa.String(64), primary_key=True),
            sa.Column(
                "template_id",
                sa.String(64),
                sa.ForeignKey("credentials.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "user_id",
                sa.Integer(),
                sa.ForeignKey("users.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "credential_id",
                sa.String(64),
                sa.ForeignKey("credentials.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column(
                "created_at",
                sa.DateTime(timezone=True),
                server_default=sa.func.now(),
                nullable=False,
            ),
            sa.UniqueConstraint("template_id", "user_id", name="uq_credential_user_connection"),
        )
        op.create_index(
            "ix_credential_user_connections_user",
            "credential_user_connections",
            ["user_id"],
        )
        op.create_index(
            "ix_credential_user_connections_credential",
            "credential_user_connections",
            ["credential_id"],
        )


def downgrade() -> None:
    bind = op.get_bind()
    if _has_table(bind, "credential_user_connections"):
        op.drop_table("credential_user_connections")
    try:
        op.drop_index("ix_credentials_is_template", table_name="credentials")
    except Exception:
        pass
    if _has_column(bind, "credentials", "is_template"):
        op.drop_column("credentials", "is_template")
