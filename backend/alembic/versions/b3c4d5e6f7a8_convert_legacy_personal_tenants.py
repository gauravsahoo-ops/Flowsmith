"""Convert legacy personal organizations with users into real tenants.

Production disables self-service registration and blocks tenantless logins.
Accounts created before the tenant rollout still point at personal
organizations, so without a data migration those users would be locked out.

This migration promotes each *used* personal organization into an active
tenant while keeping its existing ID, members, branding, and workspaces. That
preserves the old per-account isolation instead of merging unrelated users
into one shared tenant.

Revision ID: b3c4d5e6f7a8
Revises: e3f4a5b6c7d9
Create Date: 2026-12-03 16:10:00.000000
"""

from __future__ import annotations

import re
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3c4d5e6f7a8"
down_revision: str | Sequence[str] | None = "e3f4a5b6c7d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _slug(value: str) -> str:
    ascii_name = (value or "").encode("ascii", "ignore").decode("ascii")
    base = re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")
    return base[:24].strip("-") or "tenant"


def upgrade() -> None:
    bind = op.get_bind()
    used = {
        code
        for code in bind.execute(
            sa.text(
                "SELECT short_code FROM organizations "
                "WHERE short_code IS NOT NULL"
            )
        ).scalars().all()
        if code
    }

    rows = bind.execute(
        sa.text(
            """
            SELECT id, name, founder_id
            FROM organizations
            WHERE is_personal IS TRUE
              AND (
                EXISTS (
                    SELECT 1 FROM users u
                    WHERE u.organization_id = organizations.id
                )
                OR EXISTS (
                    SELECT 1 FROM organization_members m
                    WHERE m.organization_id = organizations.id
                )
              )
            ORDER BY id
            """
        )
    ).mappings().all()

    for row in rows:
        org_id = str(row["id"])
        base = _slug(str(row["name"]))
        code = base
        if code in used:
            suffix = re.sub(r"[^a-z0-9]", "", org_id.lower())[-6:] or "legacy"
            code = f"{base[:24]}-{suffix}"[:32]
        counter = 2
        while code in used:
            code = f"{base[:25]}-{counter}"[:32]
            counter += 1
        used.add(code)

        bind.execute(
            sa.text(
                "UPDATE organizations "
                "SET is_personal = false, is_active = true, short_code = :code "
                "WHERE id = :id"
            ),
            {"code": code, "id": org_id},
        )

        founder_id = row["founder_id"]
        if founder_id is not None:
            bind.execute(
                sa.text(
                    """
                    INSERT INTO organization_members
                        (organization_id, user_id, role, permission)
                    SELECT
                        CAST(:org_id AS VARCHAR(64)),
                        CAST(:user_id AS INTEGER),
                        'admin',
                        'admin'
                    WHERE EXISTS (SELECT 1 FROM users WHERE id = :user_id)
                      AND NOT EXISTS (
                          SELECT 1 FROM organization_members
                          WHERE organization_id = :org_id
                            AND user_id = :user_id
                      )
                    """
                ),
                {"org_id": org_id, "user_id": founder_id},
            )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE organizations "
            "SET is_personal = true, short_code = NULL "
            "WHERE id LIKE 'org_personal_%' "
            "AND is_personal IS FALSE"
        )
    )
