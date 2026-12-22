"""Transactional advisory locks for connector lifecycle operations."""

from __future__ import annotations

import hashlib
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session


def _lock_id(namespace: str, key: str) -> int:
    digest = hashlib.sha256(f"{namespace}:{key}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def advisory_xact_lock(db: Session, namespace: str, key: str) -> None:
    """Serialize a lifecycle mutation on PostgreSQL for the current transaction.

    Uses a signed 64-bit key derived from the (namespace, key) pair. Other
    databases (not used in production) run without the lock; the unique
    constraints on installations and active upgrade requests still enforce
    correctness there.
    """
    if db.get_bind().dialect.name != "postgresql":
        return
    db.execute(
        text("SELECT pg_advisory_xact_lock(:lock_id)"),
        {"lock_id": _lock_id(namespace, key)},
    )


def try_acquire_processing_lock(namespace: str, key: str) -> tuple[Any, int, bool]:
    """Acquire a non-blocking session advisory lock on a dedicated connection.

    Returns ``(connection, lock_id, acquired)``. The caller MUST release the
    lock with ``release_processing_lock``. Non-PostgreSQL engines return
    ``(None, 0, True)`` (single-writer test harnesses).
    """
    import app.db as dbmod

    if dbmod.engine.dialect.name != "postgresql":
        return None, 0, True
    lock_id = _lock_id(namespace, key)
    conn = dbmod.engine.connect()
    try:
        acquired = bool(
            conn.execute(
                text("SELECT pg_try_advisory_lock(:lock_id)"),
                {"lock_id": lock_id},
            ).scalar()
        )
        conn.commit()
    except Exception:
        conn.close()
        raise
    if not acquired:
        conn.close()
        return None, lock_id, False
    return conn, lock_id, True


def release_processing_lock(conn: Any, lock_id: int) -> None:
    if conn is None:
        return
    try:
        conn.execute(
            text("SELECT pg_advisory_unlock(:lock_id)"),
            {"lock_id": lock_id},
        )
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        conn.close()
