"""Schema parity check: alembic migrations vs SQLAlchemy create_all.

Builds one schema from `alembic upgrade head` and another from
`Base.metadata.create_all`, then diffs tables, columns, and index names.
Any drift means the migration chain no longer matches what a fresh app
boot creates — release-blocking.

Usage (requires a reachable PostgreSQL; creates/drops two scratch DBs):
    python scripts/check_schema_parity.py
Exit code 0 = identical, 1 = drift, 2 = could not run.
"""

from __future__ import annotations

import os
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from sqlalchemy import create_engine, inspect  # noqa: E402

from app.config import get_settings  # noqa: E402


def _introspect(url: str) -> tuple[dict[str, set[str]], dict[str, set[str]]]:
    """Return (columns_by_table, indexes_by_table).

    Indexes are compared by name; a model/migration pair that drifts on
    indexes (added to one side only) is release-blocking just like column
    drift — index-only changes are otherwise invisible to this gate.
    """
    engine = create_engine(url)
    insp = inspect(engine)
    cols: dict[str, set[str]] = {}
    idxs: dict[str, set[str]] = {}
    for table in sorted(insp.get_table_names()):
        cols[table] = {c["name"] for c in insp.get_columns(table)}
        names: set[str] = set()
        for i in insp.get_indexes(table):
            n = i.get("name")
            if n:
                names.add(n)
        idxs[table] = names
    engine.dispose()
    return cols, idxs


# Index variances must be empty: every prior entry was repaired
# (perf indexes declared in models; redundant files constraint dropped;
# rag constraint named). Add an entry here ONLY with reviewed justification
# in the comment — anything unlisted fails the gate.
INDEX_PARITY_KNOWN: set[tuple[str, str, str]] = set()


# Tables retained in the migration chain for existing deployments but no
# longer modelled. Billing/usage was removed on 2026-11-20; the table and
# its data are intentionally kept dormant so the feature can be restored.
DORMANT_TABLES: set[str] = {"subscriptions"}


def main() -> int:
    from sqlalchemy.engine import make_url

    base = make_url(get_settings().database_url)
    if base.drivername == "postgresql":
        base = base.set(drivername="postgresql+psycopg")
    if base.host == "localhost":
        base = base.set(host="127.0.0.1")
    run_id = uuid4().hex
    alembic_db = f"alembic_schema_probe_{run_id}"
    all_db = f"createall_schema_probe_{run_id}"
    alembic_url, all_url = (
        base.set(database=db).render_as_string(hide_password=False)
        for db in (alembic_db, all_db)
    )
    admin = create_engine(base.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with ExitStack() as cleanup:
        cleanup.callback(admin.dispose)
        conn = cleanup.enter_context(admin.connect())
        for db in (alembic_db, all_db):
            conn.exec_driver_sql(f'CREATE DATABASE "{db}"')
            cleanup.callback(conn.exec_driver_sql, f'DROP DATABASE "{db}"')

        env = {**os.environ, "DATABASE_URL": alembic_url}
        r = subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", "upgrade", "head"],
            cwd=BACKEND, env=env, capture_output=True, text=True,
        )
        if r.returncode != 0:
            print(r.stdout[-2000:])
            print(r.stderr[-2000:])
            print("FAIL: alembic upgrade head did not succeed.")
            return 2

        # Production startup also runs Alembic. Select fresh development
        # bootstrap here so the two sides always exercise independent paths.
        env2 = {**os.environ, "DATABASE_URL": all_url, "APP_ENV": "development"}
        r2 = subprocess.run(
            [sys.executable, "-c", "from app.db import init_db; init_db()"],
            cwd=BACKEND, env=env2, capture_output=True, text=True,
        )
        if r2.returncode != 0:
            print(r2.stderr[-2000:])
            print("FAIL: create_all did not succeed.")
            return 2

        mig, mig_idx = _introspect(alembic_url)
        cur, cur_idx = _introspect(all_url)

        problems = []
        for table in sorted(set(mig) | set(cur)):
            if table in ("alembic_version", "vector_collections"):
                continue
            if table in DORMANT_TABLES:
                continue
            if table not in mig:
                problems.append(f"table '{table}': missing from migrations")
            elif table not in cur:
                problems.append(f"table '{table}': extra in migrations")
            else:
                missing = cur[table] - mig[table]
                extra = mig[table] - cur[table]
                for c in sorted(missing):
                    problems.append(f"table '{table}': column '{c}' missing from migrations")
                for c in sorted(extra):
                    problems.append(f"table '{table}': column '{c}' extra in migrations")
                missing_idx = cur_idx.get(table, set()) - mig_idx.get(table, set())
                extra_idx = mig_idx.get(table, set()) - cur_idx.get(table, set())
                for i in sorted(missing_idx):
                    if (table, i, "missing") in INDEX_PARITY_KNOWN:
                        print(f"  (known index variance, tolerated: table '{table}' index '{i}' model-only)")
                    else:
                        problems.append(f"table '{table}': index '{i}' missing from migrations")
                for i in sorted(extra_idx):
                    if (table, i, "extra") in INDEX_PARITY_KNOWN:
                        print(f"  (known index variance, tolerated: table '{table}' index '{i}' migration-only)")
                    else:
                        problems.append(f"table '{table}': index '{i}' extra in migrations")

        if problems:
            print("SCHEMA DRIFT detected:")
            for p in problems:
                print(f"  - {p}")
            return 1
        print(f"OK: migrations match models ({len(mig)} tables).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
