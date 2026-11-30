"""SQLite portability regression for the database job queue.

The live Salesforce acceptance harness boots the real API/worker stack on a
temporary SQLite database. The queue therefore must support SQLite without
PostgreSQL-only ``FOR UPDATE SKIP LOCKED`` or array binding.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

import app.queue.db_queue as db_queue_module
from app.models import Execution, Job
from app.models.job import CLAIMED, QUEUED
from app.queue.db_queue import DbJobQueue


def _payload() -> dict:
    return {
        "workflow_data": {"id": "wf_sqlite", "name": "SQLite", "nodes": [], "connections": []},
        "trigger_items": [{}],
        "trigger": "manual",
        "user_id": 1,
        "workflow_id": "wf_sqlite",
        "version": 1,
    }


def _sqlite_queue(tmp_path, monkeypatch):
    engine = create_engine(
        f"sqlite:///{tmp_path / 'queue.db'}",
        connect_args={"check_same_thread": False},
    )
    Job.__table__.create(engine)
    session_factory = sessionmaker(bind=engine)
    monkeypatch.setattr(db_queue_module, "get_session", lambda: session_factory())
    return DbJobQueue(), session_factory


def test_sqlite_claim_is_fifo_and_exclusive(tmp_path, monkeypatch):
    queue, _ = _sqlite_queue(tmp_path, monkeypatch)

    assert queue.enqueue("job_0", "exec_0", _payload())
    assert queue.enqueue("job_1", "exec_1", _payload())

    first = queue.claim()
    assert first is not None
    assert first.id == "job_0"
    assert first.status == "claimed"
    assert first.attempts == 1

    second = queue.claim()
    assert second is not None
    assert second.id == "job_1"

    assert queue.claim() is None


def test_new_claim_has_a_lease_before_first_heartbeat(tmp_path, monkeypatch):
    queue, _ = _sqlite_queue(tmp_path, monkeypatch)
    assert queue.enqueue("job_live", "exec_live", _payload())
    assert queue.claim() is not None
    assert queue.recover_stale(stale_after_s=60) == 0
    assert queue.claim() is None


def test_requeue_respects_claim_heartbeat(tmp_path, monkeypatch):
    monkeypatch.setattr(db_queue_module.get_settings(), "worker_stale_seconds", 10)
    queue, sessions = _sqlite_queue(tmp_path, monkeypatch)
    assert queue.enqueue("job_resume", "exec_resume", _payload())
    assert queue.claim() is not None
    resumed = {**_payload(), "version": 2}
    assert not queue.requeue("exec_resume", resumed)
    with sessions() as db:
        db.get(Job, "job_resume").heartbeat_at = datetime.now(UTC) - timedelta(seconds=20)
        db.commit()
    assert queue.requeue("exec_resume", resumed)
    assert queue.claim().version == 2


def test_sqlite_recover_stale_requeues_portably(tmp_path, monkeypatch):
    queue, session_factory = _sqlite_queue(tmp_path, monkeypatch)
    assert queue.enqueue("job_stale", "exec_stale", _payload())

    claimed = queue.claim()
    assert claimed is not None

    session = session_factory()
    try:
        row = session.get(Job, "job_stale")
        row.status = CLAIMED
        row.claimed_at = datetime.now(UTC) - timedelta(minutes=10)
        row.heartbeat_at = datetime.now(UTC) - timedelta(minutes=10)
        session.commit()
    finally:
        session.close()

    assert queue.recover_stale(stale_after_s=1) == 1

    # The original worker may finish after its lease expired.
    queue.complete(claimed.id)
    recovered = queue.claim()
    assert recovered is not None
    assert recovered.id == "job_stale"
    assert recovered.attempts == 2


def test_sqlite_claim_skips_future_retry(tmp_path, monkeypatch):
    queue, session_factory = _sqlite_queue(tmp_path, monkeypatch)
    assert queue.enqueue("job_later", "exec_later", _payload())

    session = session_factory()
    try:
        row = session.get(Job, "job_later")
        row.status = QUEUED
        row.next_retry_at = datetime.now(UTC) + timedelta(hours=1)
        session.commit()
    finally:
        session.close()

    assert queue.claim() is None


@pytest.mark.parametrize("max_attempts", [1, 3])
def test_recovery_skips_claim_renewed_after_selection(tmp_path, monkeypatch, max_attempts):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "queue_max_attempts", max_attempts)
    queue, sessions = _sqlite_queue(tmp_path, monkeypatch)
    assert queue.enqueue("job_race", "exec_race", _payload())
    assert queue.claim() is not None
    with sessions() as db:
        engine = db.get_bind()
        Execution.__table__.create(engine)
        db.get(Job, "job_race").heartbeat_at = datetime.now(UTC) - timedelta(minutes=2)
        db.commit()

    # Interleave a renewed heartbeat between the stale scan and its write.
    @event.listens_for(engine, "before_cursor_execute")
    def renew_claim(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().upper().startswith("UPDATE JOBS"):
            cursor.execute(
                "UPDATE jobs SET heartbeat_at = ? WHERE id = ?",
                (datetime.now(UTC).isoformat(" "), "job_race"),
            )

    assert queue.recover_stale(stale_after_s=60) == 0
    with sessions() as db:
        assert db.get(Job, "job_race").status == CLAIMED
