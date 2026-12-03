"""Destructively reset the platform to a clean tenant installation.

Deletes every row from every modelled table (users, tenants, workspaces,
workflows, executions, credentials, settings, ...), then re-creates the
superadmin from SUPERADMIN_EMAIL / SUPERADMIN_PASSWORD. The Alembic schema and
its version row are preserved, so no migration is re-run.

This is a one-off operator tool for the tenant rollout, not something the app
runs automatically. It requires --yes.

Usage (from backend/):
    python scripts/reset_platform.py --yes
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db import Base, get_session  # noqa: E402
from app.services.tenants import ensure_superadmin  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Required confirmation: delete all rows in every application table.",
    )
    args = parser.parse_args()
    if not args.yes:
        print("Refusing to wipe data without --yes.")
        return 2

    db = get_session()
    try:
        for table in reversed(Base.metadata.sorted_tables):
            db.execute(table.delete())
        db.commit()
        user = ensure_superadmin(db)
    finally:
        db.close()

    if user is None:
        print("All rows deleted, but no superadmin was seeded.")
        print("Set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD, then retry.")
        return 1
    print(f"Platform reset complete. Superadmin: {user.email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
