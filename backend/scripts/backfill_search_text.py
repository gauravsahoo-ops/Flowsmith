"""Bound oversized historical execution ``search_text`` values.

New finalized executions already store a compact <=32 KiB search index. This
targeted utility backfills legacy rows so the executions table and trigram GIN
index stop carrying multi-MB repeated trace payloads.

Usage (from the repo root; dry-run by default):
    python backend/scripts/backfill_search_text.py
    python backend/scripts/backfill_search_text.py --apply
    python backend/scripts/backfill_search_text.py --apply --mode rebuild --batch-size 25
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.db import get_session  # noqa: E402
from app.services.telemetry_service import (  # noqa: E402
    MAX_EXECUTION_SEARCH_TEXT_CHARS,
    backfill_oversized_execution_search_text,
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--mode",
        choices=("truncate", "rebuild"),
        default="truncate",
        help="truncate: fast SQL slice of the existing prefix; rebuild: recompute compact index from stored trace (includes rows already at the limit).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=100,
        help="Rows committed per batch (default: 100).",
    )
    parser.add_argument(
        "--max-rows",
        type=int,
        default=None,
        help="Process at most N oversized rows.",
    )
    parser.add_argument(
        "--max-chars",
        type=int,
        default=MAX_EXECUTION_SEARCH_TEXT_CHARS,
        help="Search-text character budget (default: %(default)s).",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist updates. Without this flag the run is a read-only dry-run.",
    )
    args = parser.parse_args()

    db = get_session()
    try:
        result = backfill_oversized_execution_search_text(
            db,
            mode=args.mode,
            max_chars=args.max_chars,
            batch_size=args.batch_size,
            max_rows=args.max_rows,
            dry_run=not args.apply,
        )
    finally:
        db.close()

    print(json.dumps(result, indent=2))
    if result["dry_run"]:
        print(
            "[INFO] Dry-run only. Re-run with --apply to persist the bounded search_text backfill.",
            file=sys.stderr,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
