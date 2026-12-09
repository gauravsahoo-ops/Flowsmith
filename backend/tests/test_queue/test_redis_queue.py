"""Redis queue backend tests (Phase 15, spec 34/58) against fakeredis.

The same contract as the DB backend: FIFO order, atomic single claim,
completion, duplicate guard and stale-claim recovery.
"""

from __future__ import annotations

import time
from typing import Any

import fakeredis
import pytest

from app.queue import redis_queue as rq


@pytest.fixture
def redis_queue(monkeypatch):
    server = fakeredis.FakeServer()
    redis = fakeredis.FakeRedis(server=server, decode_responses=True)

    class QueueForTest(rq.RedisJobQueue):
        def __init__(self) -> None:
            self._conn = redis

    monkeypatch.setattr("app.queue.redis_queue._now", lambda: str(time.time()))
    yield QueueForTest()


def _payload(name: str = "wf_1") -> dict[str, Any]:
    return {
        "workflow_data": {"id": "wf_1", "name": name, "nodes": [], "connections": []},
        "trigger_items": [{}],
        "trigger": "manual",
        "user_id": 1,
        "workflow_id": "wf_1",
        "version": 1,
    }


def test_fifo_order(redis_queue):
    for i in range(3):
        assert redis_queue.enqueue(f"job_{i}", f"exec_{i}", _payload(name=f"wf_{i}"))
    got = [redis_queue.claim().id for _ in range(3)]
    assert got == ["job_0", "job_1", "job_2"]
    assert redis_queue.claim() is None


def test_claim_is_exclusive(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    first = redis_queue.claim()
    assert first.id == "job_a"
    assert first.status == "claimed"
    assert redis_queue.claim() is None


def test_claim_increments_attempts(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    job = redis_queue.claim()
    assert job.attempts == 1
    redis_queue.complete(job.id, "done")
    redis_queue.enqueue("job_b", "exec_b", _payload())
    job2 = redis_queue.claim()
    assert job2.attempts == 1


def test_duplicate_execution_rejected(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    assert redis_queue.enqueue("job_b", "exec_a", _payload()) is False


def test_complete_removes_from_processing(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    job = redis_queue.claim()
    assert redis_queue._conn.llen(rq.PROCESSING_KEY) == 1
    redis_queue.complete(job.id, "done")
    assert redis_queue._conn.llen(rq.PROCESSING_KEY) == 0


def test_heartbeat_refreshes_claim(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    job = redis_queue.claim()
    redis_queue.heartbeat(job.id)
    meta = redis_queue._conn.hgetall(rq._meta_key(job.id))
    assert float(meta["heartbeat_at"]) > 0


def test_recover_stale_requeues(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    redis_queue.claim()  # claimed, no heartbeat refresh
    time.sleep(0.05)  # let the claim heartbeat age past the threshold
    assert redis_queue.recover_stale(stale_after_s=0.01) == 1
    recovered = redis_queue.claim()
    assert recovered is not None
    assert recovered.id == "job_a"
    assert recovered.attempts == 2


def test_recover_stale_skips_fresh_claims(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    job = redis_queue.claim()
    redis_queue.heartbeat(job.id)
    assert redis_queue.recover_stale(stale_after_s=60) == 0
    assert redis_queue.claim() is None


def test_recover_stale_treats_future_heartbeat_as_stale(redis_queue):
    assert redis_queue.enqueue("job_a", "exec_a", _payload())
    job = redis_queue.claim()
    redis_queue._conn.hset(rq._meta_key(job.id), "heartbeat_at", str(time.time() + 100))
    assert redis_queue.recover_stale(stale_after_s=60) == 1  # clock skew -> stale


def test_previous_worker_cannot_renew_or_complete_another_workers_claim(redis_queue, monkeypatch):
    monkeypatch.setattr(rq, "get_worker_id", lambda: "first")
    assert redis_queue.enqueue("job_moved", "exec_moved", _payload())
    job = redis_queue.claim()
    key = rq._meta_key(job.id)
    redis_queue._conn.hset(key, "heartbeat_at", "0")
    assert redis_queue.recover_stale(1) == 1
    monkeypatch.setattr(rq, "get_worker_id", lambda: "second")
    assert redis_queue.claim().id == job.id
    current = redis_queue._conn.hgetall(key)
    monkeypatch.setattr(rq, "get_worker_id", lambda: "first")
    redis_queue.heartbeat(job.id)
    redis_queue.complete(job.id)
    assert redis_queue._conn.hgetall(key) == current
    assert redis_queue._conn.lrange(rq.PROCESSING_KEY, 0, -1) == [job.id]
    monkeypatch.setattr(rq, "get_worker_id", lambda: "second")
    redis_queue.complete(job.id)
    assert redis_queue._conn.hget(key, "status") == "done"

def test_repeated_resume_has_one_pending_delivery(redis_queue):
    assert redis_queue.enqueue("resume_job", "resume_exec", _payload())
    assert redis_queue.requeue("resume_exec", _payload("resumed"))
    assert redis_queue.requeue("resume_exec", _payload("resumed again"))
    assert redis_queue.claim().workflow_data["name"] == "resumed again"
    assert redis_queue.claim() is None


def test_enqueue_retry_after_lost_reply_has_one_delivery(redis_queue, monkeypatch):
    pipe_type = type(redis_queue._conn.pipeline())
    execute = pipe_type.execute
    lost = False

    def lose_first_reply(pipe, *args, **kwargs):
        nonlocal lost
        result = execute(pipe, *args, **kwargs)
        if not lost:
            lost = True
            raise ConnectionError("lost response after commit")
        return result

    monkeypatch.setattr(pipe_type, "execute", lose_first_reply)
    assert not redis_queue.enqueue("first_job", "one_execution", _payload())
    assert not redis_queue.enqueue("second_job", "one_execution", _payload())
    assert redis_queue.claim().id == "first_job"
    assert redis_queue.claim() is None

def test_sweep_cannot_republish_job_during_claim(redis_queue, monkeypatch):
    assert redis_queue.enqueue("new_claim", "new_exec", _payload())
    conn = redis_queue._conn
    move = conn.lmove

    def sweep_after_move(*args):
        moved = move(*args)
        if moved:
            redis_queue.recover_stale(60)
        return moved

    monkeypatch.setattr(conn, "lmove", sweep_after_move)
    assert redis_queue.claim().id == "new_claim"
    assert redis_queue.claim() is None
    assert conn.lrange(rq.PROCESSING_KEY, 0, -1) == ["new_claim"]


def test_concurrent_sweeps_requeue_only_once(redis_queue, monkeypatch):
    assert redis_queue.enqueue("stale_job", "stale_exec", _payload())
    assert redis_queue.claim().id == "stale_job"
    conn = redis_queue._conn
    conn.hset(rq._meta_key("stale_job"), "heartbeat_at", "0")
    pipe_type = type(conn.pipeline())
    execute = pipe_type.execute
    interleaved = False

    def sweep_before_commit(pipe, *args, **kwargs):
        nonlocal interleaved
        if not interleaved:
            interleaved = True
            assert redis_queue.recover_stale(10) == 1
        return execute(pipe, *args, **kwargs)

    monkeypatch.setattr(pipe_type, "execute", sweep_before_commit)
    assert redis_queue.recover_stale(10) == 0
    assert conn.lrange(rq.QUEUE_KEY, 0, -1) == ["stale_job"]


def test_priority_enqueue_places_interactive_jobs_ahead_of_backlog(redis_queue):
    assert redis_queue.enqueue("job_bulk_1", "exec_bulk_1", _payload(name="bulk1"))
    assert redis_queue.enqueue("job_bulk_2", "exec_bulk_2", _payload(name="bulk2"))
    assert redis_queue.enqueue_priority("job_step", "exec_step", _payload(name="step"))

    assert redis_queue.claim().id == "job_step"
    assert redis_queue.claim().id == "job_bulk_1"
    assert redis_queue.claim().id == "job_bulk_2"


def test_cancel_queued_removes_unclaimed_job_from_backlog(redis_queue):
    assert redis_queue.enqueue("job_1", "exec_1", _payload())
    assert redis_queue.enqueue("job_2", "exec_2", _payload())
    assert redis_queue.cancel_queued("exec_1") is True
    assert redis_queue.cancel_queued("exec_1") is False

    claimed = redis_queue.claim()
    assert claimed is not None and claimed.id == "job_2"
    assert redis_queue.claim() is None
    # Cancelled execution id is cleared from EXECS_KEY so future retries aren't blocked.
    assert not redis_queue._conn.sismember(rq.EXECS_KEY, "exec_1")
