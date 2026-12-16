"""Prune old spilled execution node-output payloads from object storage.

Dry-run by default. Pruning removes object bytes only; execution rows stay
for audit/history. The affected node outputs are marked ``_payload_pruned``
so full-output endpoints can return an explicit 404 while previews remain.
Active, waiting/approval, and retry-linked executions are skipped.

Usage:
    python backend/scripts/prune_execution_payloads.py --older-than-days 30
    python backend/scripts/prune_execution_payloads.py --older-than-days 30 --apply
    python backend/scripts/prune_execution_payloads.py --older-than-days 30 --apply --gc-chunks
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import get_settings  # noqa: E402
from app.db import get_session  # noqa: E402
from app.services.execution_payloads import (  # noqa: E402
    gc_unreferenced_chunks,
    prune_execution_payloads,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--older-than-days",
        type=int,
        default=None,
        help="Prune terminal executions finished more than N days ago (default: EXECUTION_PAYLOAD_RETENTION_DAYS).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist deletions/markers. Without this flag the run is a dry-run.",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Consider at most N candidate executions.",
    )
    parser.add_argument(
        "--gc-chunks",
        action="store_true",
        help="Also collect content-addressed chunks no remaining manifest references.",
    )
    args = parser.parse_args()
    older_than_days = args.older_than_days
    if older_than_days is None:
        older_than_days = get_settings().execution_payload_retention_days
    if older_than_days <= 0:
        parser.error(
            "provide --older-than-days N or set EXECUTION_PAYLOAD_RETENTION_DAYS > 0"
        )

    db = get_session()
    try:
        result = prune_execution_payloads(
            db,
            older_than_days=older_than_days,
            apply=args.apply,
            limit=args.limit,
        )
        if args.gc_chunks:
            result["chunk_gc"] = gc_unreferenced_chunks(apply=args.apply)
    finally:
        db.close()
    print(json.dumps(result, indent=2))
    if not args.apply:
        print(
            "[INFO] Dry-run only. Re-run with --apply to prune payload objects.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
