"""Create/promote the platform superadmin from environment configuration.

Usage (from backend/):
    python -m app.scripts.seed_superadmin
"""

from __future__ import annotations

import sys

from app.db import get_session, init_db
from app.services.tenants import ensure_superadmin


def main() -> int:
    init_db()
    db = get_session()
    try:
        user = ensure_superadmin(db)
    finally:
        db.close()
    if user is None:
        print("No superadmin seeded. Set SUPERADMIN_EMAIL and SUPERADMIN_PASSWORD.")
        return 1
    print(f"Superadmin ready: {user.email}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
