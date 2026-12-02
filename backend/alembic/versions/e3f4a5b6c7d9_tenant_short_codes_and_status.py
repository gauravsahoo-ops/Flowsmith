"""Tenant identity: organization short codes, status, and personal flag.

Revision ID: e3f4a5b6c7d9
Revises: d5e6f7a8b9c0
Create Date: 2026-11-30 17:00:00.000000
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e3f4a5b6c7d9"
down_revision: str | Sequence[str] | None = "d5e6f7a8b9c0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _slug(value: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", (value or "").lower()).strip("-")
    return base[:24].strip("-") or "tenant"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    existing_columns = {column["name"] for column in inspector.get_columns("organizations")}

    if "short_code" not in existing_columns:
        op.add_column(
            "organizations",
            sa.Column("short_code", sa.String(length=32), nullable=True),
        )
    if "is_active" not in existing_columns:
        op.add_column(
            "organizations",
            sa.Column(
                "is_active",
                sa.Boolean(),
                server_default=sa.text("true"),
                nullable=False,
            ),
        )
    if "is_personal" not in existing_columns:
        op.add_column(
            "organizations",
            sa.Column(
                "is_personal",
                sa.Boolean(),
                server_default=sa.text("false"),
                nullable=False,
            ),
        )

    existing_indexes = {index["name"] for index in inspector.get_indexes("organizations")}
    if "ix_organizations_short_code" not in existing_indexes:
        op.create_index(
            "ix_organizations_short_code",
            "organizations",
            ["short_code"],
            unique=True,
        )

    rows = bind.execute(
        sa.text("SELECT id, name FROM organizations WHERE short_code IS NULL")
    ).mappings().all()
    used = {
        code
        for code in bind.execute(
            sa.text("SELECT short_code FROM organizations WHERE short_code IS NOT NULL")
        ).scalars().all()
        if code
    }
    for row in rows:
        base = _slug(row["name"])
        code = base
        if code in used:
            suffix = re.sub(r"[^a-z0-9]", "", str(row["id"]).lower())[-6:] or "1"
            code = f"{base[:24]}-{suffix}"[:32]
        counter = 2
        while code in used:
            code = f"{base[:25]}-{counter}"[:32]
            counter += 1
        used.add(code)
        bind.execute(
            sa.text("UPDATE organizations SET short_code = :code WHERE id = :id"),
            {"code": code, "id": row["id"]},
        )

    op.execute("UPDATE organizations SET is_active = true WHERE is_active IS NULL")
    op.execute("UPDATE organizations SET is_personal = false WHERE is_personal IS NULL")
    op.execute(
        "UPDATE organizations SET is_personal = true "
        "WHERE id LIKE 'org_personal_%'"
    )
    op.alter_column(
        "organizations",
        "is_active",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("true"),
    )
    op.alter_column(
        "organizations",
        "is_personal",
        existing_type=sa.Boolean(),
        nullable=False,
        server_default=sa.text("false"),
    )


def downgrade() -> None:
    op.drop_index("ix_organizations_short_code", table_name="organizations")
    op.drop_column("organizations", "is_personal")
    op.drop_column("organizations", "is_active")
    op.drop_column("organizations", "short_code")
