"""Execution endpoint tests (spec 51.4): run, list, detail, items, retry, cancel."""

from __future__ import annotations

import time

import pytest

from tests.test_api.conftest import (
    SLOW_TYPE,
    auth_headers,
    make_workflow,
    register,
    with_activation_trigger,
)

pytestmark = [pytest.mark.timing, pytest.mark.usefixtures("slow_node")]

WF_OK = make_workflow()
WF_FAIL = {
    "id": "wf_fail",
    "name": "Fails",
    "nodes": [
        {"id": "http", "type": "http_request", "parameters": {
            "url": "http://127.0.0.1:9/nope", "method": "GET",
        }},
    ],
    "connections": [],
    "settings": {},
}


@pytest.fixture(autouse=True)
def _slow_node_registered(slow_node):
    pass


def _setup(client):
    return auth_headers(register(client)["token"])


def _poll(client, execution_id, headers, timeout_s=15.0):
    deadline = time.monotonic() + timeout_s
    status = "running"
    while time.monotonic() < deadline:
        resp = client.get(f"/api/executions/{execution_id}", headers=headers)
        status = resp.json()["data"]["status"]
        if status not in ("running", "queued", "cancelling"):
            return resp.json()["data"]
        time.sleep(0.05)
    raise AssertionError(f"execution {execution_id} did not finish in time: {status}")


def test_run_workflow_succeeds(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    resp = client.post("/api/workflows/wf_1/run", json={"data": {"name": "Ada"}}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]

    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"] == {"trigger": "success", "transform": "success"}
    outputs = data["results"]["outputs"]["transform"]["main"]
    assert outputs == [{"greeting": "hi", "name": "Ada"}]


def test_inactive_manual_run_requests_single_item_preview(client, monkeypatch):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    captured = {}

    def fake_start(*args, **kwargs):
        captured.update(kwargs)
        return "exec_preview"

    monkeypatch.setattr("app.api.executions.start_execution", fake_start)
    resp = client.post("/api/workflows/wf_1/run", json={}, headers=headers)
    assert resp.status_code == 202
    assert captured["extra_payload"] == {"_single_item": True}

    assert client.put(
        "/api/workflows/wf_1",
        json=with_activation_trigger(WF_OK),
        headers=headers,
    ).status_code == 200
    client.patch("/api/workflows/wf_1/active", json={"active": True}, headers=headers)
    resp = client.post("/api/workflows/wf_1/run", json={}, headers=headers)
    assert resp.status_code == 202
    assert captured["extra_payload"] == {"_single_item": False}

def test_run_without_token_rejected(client):
    assert client.post("/api/workflows/wf_1/run", json={}).status_code == 401


def test_run_missing_workflow_404(client):
    headers = _setup(client)
    assert client.post("/api/workflows/ghost/run", json={}, headers=headers).status_code == 404


def test_run_failing_workflow_records_error(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_FAIL, headers=headers)
    resp = client.post("/api/workflows/wf_fail/run", json={}, headers=headers)
    execution_id = resp.json()["data"]["execution_id"]

    data = _poll(client, execution_id, headers)
    assert data["status"] == "failed"
    assert data["error"]["node_id"] == "http"
    assert data["node_statuses"]["http"] == "error"


def test_list_executions_paginated_and_filtered(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    ids = []
    for _ in range(3):
        run = client.post("/api/workflows/wf_1/run", json={}, headers=headers).json()["data"]
        ids.append(run["execution_id"])
    for execution_id in ids:
        _poll(client, execution_id, headers)
    body = client.get("/api/executions?workflow_id=wf_1&pageSize=2", headers=headers).json()
    assert body["meta"]["total"] == 3
    assert len(body["data"]) == 2
    assert body["data"][0]["status"] == "success"


def test_list_executions_rejects_invalid_start_date(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)

    resp = client.get("/api/executions?start_date=not-a-timestamp", headers=headers)

    assert resp.status_code == 422
    assert resp.json()["detail"] == "start_date must be a valid ISO-8601 timestamp."


def test_list_executions_rejects_invalid_end_date(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)

    resp = client.get("/api/executions?end_date=not-a-timestamp", headers=headers)

    assert resp.status_code == 422
    assert resp.json()["detail"] == "end_date must be a valid ISO-8601 timestamp."


def test_execution_items_paginated(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    run = client.post("/api/workflows/wf_1/run", json={}, headers=headers).json()["data"]
    execution_id = run["execution_id"]
    _poll(client, execution_id, headers)

    body = client.get(f"/api/executions/{execution_id}/items?pageSize=1", headers=headers).json()
    assert body["meta"]["total"] == 2
    assert len(body["data"]) == 1
    assert body["data"][0]["status"] == "success"


def test_execution_node_output_returns_untruncated_records(client):
    """The normal execution view is a 10-item preview; the node output
    endpoint must return the complete records array for explicit inspection."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)

    from app.db import get_session
    from app.models import Execution

    records = [
        {"_row_number": index + 1, "name": f"Record {index + 1}"}
        for index in range(282)
    ]
    with get_session() as db:
        db.merge(Execution(
            id="exec_preview_test",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="success",
            trigger="manual",
            results={
                "outputs": {
                    "csv": {
                        "main": [{
                            "summary": {"total_parsed": 282},
                            "records": records,
                            "rows": records,
                        }],
                    },
                },
            },
        ))
        db.commit()

    preview = client.get("/api/executions/exec_preview_test", headers=headers).json()["data"]
    preview_records = preview["results"]["outputs"]["csv"]["main"][0]["records"]
    assert len(preview_records) == 11
    assert preview_records[-1]["_truncated"] is True
    assert preview_records[-1]["_total_count"] == 282

    full = client.get(
        "/api/executions/exec_preview_test/nodes/csv/output",
        headers=headers,
    ).json()["data"]
    full_records = full["output"]["main"][0]["records"]
    assert len(full_records) == 282
    assert full_records[0]["name"] == "Record 1"
    assert full_records[-1]["name"] == "Record 282"


def test_execution_preview_uses_stored_results_preview(client):
    """Interactive detail must read the bounded preview instead of the full
    results payload (which can be hundreds of MB for large loops)."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)

    from app.db import get_session
    from app.models import Execution

    marker = {
        "_truncated": True,
        "_total_count": 9347,
        "_omitted": 9337,
        "_note": "... and 9,337 more items (9,347 total).",
    }
    preview_items = [{"name": f"Preview {index + 1}"} for index in range(10)] + [marker]
    with get_session() as db:
        db.merge(Execution(
            id="exec_preview_stored",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="success",
            trigger="manual",
            results={"outputs": {"csv": {"main": [{"name": "full payload"}]}}},
            results_preview={"outputs": {"csv": {"main": preview_items}}},
        ))
        db.commit()

    detail = client.get("/api/executions/exec_preview_stored", headers=headers).json()["data"]
    assert detail["results"]["outputs"]["csv"]["main"] == preview_items


def test_execution_node_output_available_while_running_via_checkpoint_and_fallback(client):
    """'Load all' on a completed upstream node must succeed while downstream nodes keep running."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)

    from app.db import get_session
    from app.models import Execution, ExecutionEvent
    from app.orchestration.run_coordinator import _persist_node_output

    records = [{"_row_number": i + 1, "name": f"Rec {i + 1}"} for i in range(501)]
    with get_session() as db:
        db.merge(Execution(
            id="exec_running_checkpoint",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="running",
            trigger="manual",
            results=None,
        ))
        db.merge(Execution(
            id="exec_running_truncated_only",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="running",
            trigger="manual",
            results=None,
        ))
        db.add(ExecutionEvent(
            execution_id="exec_running_truncated_only",
            seq=1,
            event="node.step",
            node_id="csv",
            status="success",
            payload={
                "node_id": "csv",
                "outputs": {
                    "main": [{"name": "Rec 1"}, {"_truncated": True, "_total_count": 501, "_omitted": 500}],
                },
            },
        ))
        db.merge(Execution(
            id="exec_running_small_event",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="running",
            trigger="manual",
            results=None,
        ))
        db.add(ExecutionEvent(
            execution_id="exec_running_small_event",
            seq=1,
            event="node.step",
            node_id="csv",
            status="success",
            payload={
                "node_id": "csv",
                "outputs": {"main": [{"name": "Only 1"}, {"name": "Only 2"}]},
            },
        ))
        db.commit()
        bind = db.get_bind()

    _persist_node_output(
        bind,
        "exec_running_checkpoint",
        "csv",
        {"main": [{"summary": {"total_parsed": 501}, "records": records}]},
    )

    res = client.get("/api/executions/exec_running_checkpoint/nodes/csv/output", headers=headers)
    assert res.status_code == 200
    assert len(res.json()["data"]["output"]["main"][0]["records"]) == 501

    # Giant outputs (> _DB_CHECKPOINT_NODE_MAX_BYTES) skip DB bloat and serve via ObjectStore.
    import app.orchestration.run_coordinator as rc_mod

    giant_blob = "x" * 2048
    giant_records = [{"_row_number": i + 1, "blob": giant_blob} for i in range(1200)]
    with get_session() as db:
        db.merge(Execution(
            id="exec_running_giant_objectstore",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="running",
            trigger="manual",
            results=None,
        ))
        db.commit()
        bind_giant = db.get_bind()

    _persist_node_output(
        bind_giant,
        "exec_running_giant_objectstore",
        "csv",
        {"main": [{"records": giant_records}]},
    )
    with get_session() as db:
        ex_giant = db.get(Execution, "exec_running_giant_objectstore")
        assert ex_giant is not None and ex_giant.results is None

    res_giant = client.get("/api/executions/exec_running_giant_objectstore/nodes/csv/output", headers=headers)
    assert res_giant.status_code == 200
    assert len(res_giant.json()["data"]["output"]["main"][0]["records"]) == 1200

    # Finalizing huge results spills oversized nodes out of DB JSON while preserving full reads & replay hydration.
    compact, spilled = rc_mod._compact_db_results(
        "exec_running_giant_objectstore",
        {"outputs": {"csv": {"main": [{"records": giant_records}]}}, "inputs": {"csv": [{"records": giant_records}]}},
    )
    assert spilled == {"csv"}
    assert compact is not None
    assert compact["outputs"]["csv"] == {"_spilled_to_object_store": True}
    with get_session() as db:
        ex_giant = db.get(Execution, "exec_running_giant_objectstore")
        assert ex_giant is not None
        ex_giant.status = "success"
        ex_giant.results = compact
        db.commit()
    res_spilled = client.get("/api/executions/exec_running_giant_objectstore/nodes/csv/output", headers=headers)
    assert res_spilled.status_code == 200
    assert len(res_spilled.json()["data"]["output"]["main"][0]["records"]) == 1200
    hydrated = rc_mod._hydrate_spilled_outputs("exec_running_giant_objectstore", compact["outputs"])
    assert len(hydrated["csv"]["main"][0]["records"]) == 1200

    rc_mod._cleanup_node_output_cache("exec_running_checkpoint", {"csv"})
    rc_mod._cleanup_node_output_cache("exec_running_giant_objectstore", {"csv"})

    # Never pass off a preview-truncated step event as the full dataset.
    res_trunc = client.get("/api/executions/exec_running_truncated_only/nodes/csv/output", headers=headers)
    assert res_trunc.status_code == 404
    assert "still running" in res_trunc.json()["detail"].lower()

    # Complete untruncated step events (< preview cap) are recoverable mid-run.
    res_small = client.get("/api/executions/exec_running_small_event/nodes/csv/output", headers=headers)
    assert res_small.status_code == 200
    assert [row["name"] for row in res_small.json()["data"]["output"]["main"]] == ["Only 1", "Only 2"]


def test_execution_node_output_paged_api_and_streaming_download(client):
    """Large outputs are paged/streamed without returning the full payload."""
    import json
    import uuid

    from app.db import get_session
    from app.models import Execution
    from app.objectstore.factory import get_object_store
    from app.services.execution_payloads import (
        delete_node_output_payload,
        store_node_output,
    )

    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    execution_id = f"exec_paged_{uuid.uuid4().hex[:8]}"
    with get_session() as db:
        db.merge(
            Execution(
                id=execution_id,
                workflow_id=WF_OK["id"],
                user_id=1,
                workflow_version=1,
                workflow_data=WF_OK,
                status="success",
                trigger="manual",
                results=None,
            )
        )
        db.commit()

    records = [
        {
            "id": i,
            "name": f"Record {i}",
            "blob": "x" * 100,
            "api_key": "secret-value-should-not-leak",
        }
        for i in range(420)
    ]
    store_node_output(
        execution_id,
        "csv",
        {"main": records, "meta": {"count": len(records)}},
        allow_chunked=True,
        force_chunked=True,
    )

    meta = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output/meta", headers=headers
    )
    assert meta.status_code == 200, meta.text
    meta_data = meta.json()["data"]
    assert meta_data["chunked"] is True
    path_entry = next(p for p in meta_data["paths"] if p["path"] == "/main")
    assert path_entry["count"] == 420
    assert path_entry["columns"] == ["id", "name", "blob", "api_key"]

    page = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output/items",
        params={"path": "/main", "offset": 400, "limit": 50},
        headers=headers,
    )
    assert page.status_code == 200, page.text
    page_data = page.json()["data"]
    assert [item["id"] for item in page_data["items"]] == list(range(400, 420))
    assert page_data["total"] == 420
    assert page_data["has_more"] is False
    assert page_data["next_offset"] is None
    assert all(
        item["api_key"] != "secret-value-should-not-leak"
        for item in page_data["items"]
    )

    search = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output/items",
        params={"path": "/main", "search": "Record 419", "limit": 10},
        headers=headers,
    )
    assert search.status_code == 200, search.text
    search_data = search.json()["data"]
    assert search_data["total"] == 1
    assert search_data["items"][0]["id"] == 419

    ndjson = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output/download",
        params={"path": "/main", "format": "ndjson"},
        headers=headers,
    )
    assert ndjson.status_code == 200
    lines = ndjson.text.splitlines()
    assert len(lines) == 420
    assert json.loads(lines[0])["id"] == 0
    assert "secret-value-should-not-leak" not in ndjson.text

    csv_resp = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output/download",
        params={"path": "/main", "format": "csv"},
        headers=headers,
    )
    assert csv_resp.status_code == 200
    csv_lines = csv_resp.text.splitlines()
    assert csv_lines[0].startswith("id,name,blob,api_key")
    assert len(csv_lines) == 421

    full = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output", headers=headers
    )
    assert full.status_code == 200
    assert len(full.json()["data"]["output"]["main"]) == 420
    assert "secret-value-should-not-leak" not in full.text

    manifest = None
    try:
        from app.services.execution_payloads import _read_manifest

        manifest = _read_manifest(execution_id, "csv")
    finally:
        delete_node_output_payload(execution_id, "csv")
        if manifest:
            store = get_object_store()
            for entry in manifest.get("paths") or []:
                for chunk in entry.get("chunks") or []:
                    store.delete(chunk["key"])


def test_prune_execution_payloads_dry_run_and_apply(client):
    import uuid
    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import Execution
    from app.objectstore.factory import get_object_store
    from app.services.execution_payloads import (
        _read_manifest,
        node_output_storage_prefix,
        prune_execution_payloads,
        store_node_output,
    )

    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    execution_id = f"exec_prune_{uuid.uuid4().hex[:8]}"
    old = datetime.now(UTC) - timedelta(days=45)
    with get_session() as db:
        db.merge(
            Execution(
                id=execution_id,
                workflow_id=WF_OK["id"],
                user_id=1,
                workflow_version=1,
                workflow_data=WF_OK,
                status="success",
                trigger="manual",
                started_at=old,
                finished_at=old,
                results={"outputs": {"csv": {"_spilled_to_object_store": True}}},
            )
        )
        db.commit()

    store_node_output(
        execution_id,
        "csv",
        {"main": [{"id": i, "name": f"Row {i}"} for i in range(120)]},
        allow_chunked=True,
        force_chunked=True,
    )
    manifest = _read_manifest(execution_id, "csv")
    assert manifest is not None
    chunk_keys = [
        chunk["key"]
        for entry in manifest.get("paths") or []
        for chunk in entry.get("chunks") or []
    ]
    store = get_object_store()
    prefix = node_output_storage_prefix(execution_id)
    assert store.list_keys(prefix)

    db = get_session()
    try:
        dry = prune_execution_payloads(db, older_than_days=30, apply=False)
        assert dry["pruned_executions"] >= 1
        assert store.list_keys(prefix)
        applied = prune_execution_payloads(db, older_than_days=30, apply=True)
        assert applied["pruned_executions"] >= 1
        assert store.list_keys(prefix) == []
    finally:
        db.close()
        for key in chunk_keys:
            store.delete(key)

    db = get_session()
    try:
        row = db.get(Execution, execution_id)
        assert row is not None
        assert row.results["_payload_pruned"] is True
        assert row.results["outputs"]["csv"] == {"_payload_pruned": True}
    finally:
        db.close()

    pruned = client.get(
        f"/api/executions/{execution_id}/nodes/csv/output", headers=headers
    )
    assert pruned.status_code == 404
    assert "retention policy" in pruned.json()["detail"].lower()


def test_get_execution_404_for_other_user(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    run = client.post("/api/workflows/wf_1/run", json={}, headers=headers).json()["data"]
    execution_id = run["execution_id"]
    _poll(client, execution_id, headers)

    token_b = register(client, email="b@b.com", password="Password123!")["token"]
    assert client.get(f"/api/executions/{execution_id}", headers=auth_headers(token_b)).status_code == 404


def test_retry_recreates_execution_from_snapshot(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_FAIL, headers=headers)
    first = client.post("/api/workflows/wf_fail/run", json={}, headers=headers).json()["data"]
    _poll(client, first["execution_id"], headers)

    retry = client.post(f"/api/executions/{first['execution_id']}/retry", json={}, headers=headers)
    assert retry.status_code == 202
    new_id = retry.json()["data"]["execution_id"]
    assert new_id != first["execution_id"]
    data = _poll(client, new_id, headers)
    assert data["status"] == "failed"
    assert data["workflow_version"] == 1


def test_retry_missing_execution_404(client):
    headers = _setup(client)
    assert client.post("/api/executions/ghost/retry", json={}, headers=headers).status_code == 404


def test_cancel_running_execution(client):
    headers = _setup(client)
    wf = {
        "id": "wf_slow",
        "name": "Slow",
        "nodes": [{"id": "slow", "type": SLOW_TYPE, "parameters": {}}],
        "connections": [],
        "settings": {},
    }
    client.post("/api/workflows", json=wf, headers=headers)
    run = client.post("/api/workflows/wf_slow/run", json={}, headers=headers).json()["data"]
    execution_id = run["execution_id"]

    time.sleep(0.2)
    cancel = client.post(f"/api/executions/{execution_id}/cancel", json={}, headers=headers)
    assert cancel.status_code == 200
    data = _poll(client, execution_id, headers)
    assert data["status"] == "cancelled"


def test_cancel_queued_execution_immediately_cancels(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    from app.db import get_session
    from app.models import Execution
    with get_session() as db:
        rec = Execution(
            id="exec_test_queued",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="queued",
            trigger="manual",
        )
        db.merge(rec)
        db.commit()

    res = client.post("/api/executions/exec_test_queued/cancel", json={}, headers=headers)
    assert res.status_code == 200
    assert res.json()["data"]["status"] == "cancelled"

    detail = client.get("/api/executions/exec_test_queued", headers=headers).json()["data"]
    assert detail["status"] == "cancelled"


def test_force_cancel_already_cancelling_execution(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    from app.db import get_session
    from app.models import Execution
    with get_session() as db:
        rec = Execution(
            id="exec_test_cancelling",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="cancelling",
            trigger="manual",
        )
        db.merge(rec)
        db.commit()

    res = client.post("/api/executions/exec_test_cancelling/cancel", json={}, headers=headers)
    assert res.status_code == 200
    assert res.json()["data"]["status"] == "cancelled"

    detail = client.get("/api/executions/exec_test_cancelling", headers=headers).json()["data"]
    assert detail["status"] == "cancelled"


def test_cancel_finished_execution_conflicts(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    run = client.post("/api/workflows/wf_1/run", json={}, headers=headers).json()["data"]
    execution_id = run["execution_id"]
    _poll(client, execution_id, headers)
    assert client.post(f"/api/executions/{execution_id}/cancel", json={}, headers=headers).status_code == 409


def test_workflow_timeout_marks_execution_timeout(client):
    headers = _setup(client)
    wf = {
        "id": "wf_timeout",
        "name": "Timing out",
        "nodes": [{"id": "slow", "type": SLOW_TYPE, "parameters": {}}],
        "connections": [],
        "settings": {"timeout_seconds": 0.3},
    }
    client.post("/api/workflows", json=wf, headers=headers)
    run = client.post("/api/workflows/wf_timeout/run", json={}, headers=headers).json()["data"]
    execution_id = run["execution_id"]

    deadline = time.monotonic() + 15
    status = "running"
    while time.monotonic() < deadline:
        status = client.get(f"/api/executions/{execution_id}", headers=headers).json()["data"]["status"]
        if status not in ("running", "queued", "cancelling"):
            break
        time.sleep(0.2)
    assert status == "timeout"


# ──────────────────────────────────────────────────────────────────────
# Tests for run-node and run-to-node (Phase 17: node editor modal)
# ──────────────────────────────────────────────────────────────────────

WF_MULTI = {
    "id": "wf_multi",
    "name": "Multi-node",
    "nodes": [
        {"id": "trigger", "type": "manual_trigger", "parameters": {}},
        {"id": "code", "type": "code", "parameters": {"code": "return [{'x': 1}]", "language": "python"}},
        {"id": "http", "type": "http_request", "parameters": {
            "url": "http://127.0.0.1:9/data", "method": "GET",
        }},
        {"id": "set_data", "type": "set_data", "parameters": {"fields": {"greeting": "hi"}}},
    ],
    "connections": [
        {"source": "trigger", "target": "code"},
        {"source": "code", "target": "http"},
        {"source": "http", "target": "set_data"},
    ],
    "settings": {},
}


def test_run_node_standalone_code(client):
    """Execute a single code node in isolation."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-node", json={"node_id": "code"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"]["code"] == "success"


def test_node_output_has_data_rejects_empty_placeholders():
    """Run-node source selection only counts real upstream output as data."""
    from app.api.executions import _node_output_has_data

    assert not _node_output_has_data(None)
    assert not _node_output_has_data({"main": []})
    assert not _node_output_has_data({"main": [{}]})
    assert not _node_output_has_data({"main": [], "done": []})
    assert _node_output_has_data({"main": [{"value": 1}]})
    assert _node_output_has_data({"true": [{"value": 1}], "false": []})
    assert _node_output_has_data({"_spilled_to_object_store": True})


def test_run_node_ignores_partial_source_and_uses_latest_complete(client):
    """Execute Step must reuse a prior complete run, not an empty partial run."""
    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import Execution
    from app.models.monitoring_telemetry import ExecutionStep

    wf = {
        "id": "wf_source",
        "name": "Source selection",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "up",
                "type": "set_data",
                "parameters": {"fields": {"value": "FULL"}},
            },
            {
                "id": "target",
                "type": "set_data",
                "parameters": {"fields": {"seen": "{{ $json.value }}"}},
            },
        ],
        "connections": [
            {"source": "trigger", "target": "up"},
            {"source": "up", "target": "target"},
        ],
        "settings": {},
    }

    account = register(client)
    headers = auth_headers(account["token"])
    user_id = account.get("id") or account.get("user", {}).get("id")
    client.post("/api/workflows", json=wf, headers=headers)

    now = datetime.now(UTC)
    db = get_session()
    try:
        db.add_all([
            Execution(
                id="exec_partial_source",
                workflow_id="wf_source",
                user_id=user_id,
                workflow_version=1,
                workflow_data=wf,
                trigger="manual",
                trigger_data=[{"seed": "partial"}],
                status="success",
                started_at=now,
                results={"outputs": {
                    "trigger": {"main": [{"seed": "partial"}]},
                    "up": {"main": []},
                    "target": {"main": []},
                }},
            ),
            Execution(
                id="exec_complete_source",
                workflow_id="wf_source",
                user_id=user_id,
                workflow_version=1,
                workflow_data=wf,
                trigger="manual",
                trigger_data=[{"seed": "complete"}],
                status="success",
                started_at=now - timedelta(minutes=5),
                results={"outputs": {
                    "trigger": {"main": [{"seed": "complete"}]},
                    "up": {"main": [{"value": "FULL"}]},
                    "target": {"main": [{"value": "FULL"}]},
                }},
            ),
        ])
        db.flush()
        # Production runs have step telemetry; the partial source intentionally
        # has none so this also exercises the compact-results fallback.
        db.add(ExecutionStep(
            id="step_complete_up",
            execution_id="exec_complete_source",
            node_id="up",
            node_type="set_data",
            status="success",
            started_at=now - timedelta(minutes=5),
            outputs={"main": [{"value": "FULL"}]},
        ))
        db.commit()
    finally:
        db.close()

    resp = client.post(
        "/api/workflows/wf_source/run-node",
        json={"node_id": "target", "source_execution_id": "exec_partial_source"},
        headers=headers,
    )
    assert resp.status_code == 202, resp.text
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success", data
    assert data["results"]["outputs"]["up"]["main"][0]["value"] == "FULL"
    assert data["results"]["outputs"]["target"]["main"][0]["value"] == "FULL"


def test_run_node_standalone_trigger(client):
    """Execute a trigger node in isolation."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-node", json={"node_id": "trigger"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"]["trigger"] == "success"


def test_run_node_standalone_set_data(client):
    """Execute a set_data node in isolation."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-node", json={"node_id": "set_data"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"]["set_data"] == "success"


def test_run_node_invalid_node_404(client):
    """Run-node with unknown node_id returns 404."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-node", json={"node_id": "ghost"}, headers=headers)
    assert resp.status_code == 404


def test_run_to_node_code(client):
    """Run up to and including the code node (trigger + code run, rest skipped)."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-to-node", json={"node_id": "code"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"]["trigger"] == "success"
    assert data["node_statuses"]["code"] == "success"


def test_run_to_node_set_data(client):
    """Run up to set_data — trigger, code, and http should run."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-to-node", json={"node_id": "set_data"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] in ("success", "failed")
    assert data["node_statuses"]["trigger"] == "success"
    assert data["node_statuses"]["code"] == "success"
    assert data["node_statuses"]["http"] in ("success", "error", "failed")


def test_run_to_node_trigger_only(client):
    """Run-to-node with the trigger means only trigger runs."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-to-node", json={"node_id": "trigger"}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]
    data = _poll(client, execution_id, headers)
    assert data["status"] == "success"
    assert data["node_statuses"]["trigger"] == "success"


def test_run_to_node_invalid_404(client):
    """Run-to-node with unknown node_id returns 404."""
    headers = _setup(client)
    client.post("/api/workflows", json=WF_MULTI, headers=headers)
    resp = client.post("/api/workflows/wf_multi/run-to-node", json={"node_id": "ghost"}, headers=headers)
    assert resp.status_code == 404


def test_run_node_without_auth_rejected(client):
    """run-node without token returns 401."""
    client.post("/api/workflows", json=WF_MULTI)
    assert client.post("/api/workflows/wf_multi/run-node", json={"node_id": "code"}).status_code == 401


def test_run_to_node_without_auth_rejected(client):
    """run-to-node without token returns 401."""
    client.post("/api/workflows", json=WF_MULTI)
    assert client.post("/api/workflows/wf_multi/run-to-node", json={"node_id": "code"}).status_code == 401


def test_run_node_reuses_upstream_output_and_trace(client):
    """When running a specific node, it preserves and shows the input from the previous node
    and the input of the currently running node."""
    headers = _setup(client)
    wf_chain = {
        "id": "wf_chain_test",
        "name": "Chain Test",
        "nodes": [
            {"id": "node1", "type": "code", "parameters": {"code": "return [{'order_id': 42, 'customer': 'Alice'}]", "language": "python"}},
            {"id": "node2", "type": "code", "parameters": {"code": "return [{'doubled': items[0]['order_id'] * 2}]", "language": "python"}},
        ],
        "connections": [
            {"source": "node1", "target": "node2"},
        ],
        "settings": {},
    }
    client.post("/api/workflows", json=wf_chain, headers=headers)

    # 1. Run node1 first so it produces output
    r1 = client.post("/api/workflows/wf_chain_test/run-node", json={"node_id": "node1"}, headers=headers)
    assert r1.status_code == 202
    exec1_id = r1.json()["data"]["execution_id"]
    data1 = _poll(client, exec1_id, headers)
    assert data1["status"] == "success"
    assert "node1" in data1["results"]["outputs"]

    # 2. Run node2 via run-node with source_execution_id
    r2 = client.post("/api/workflows/wf_chain_test/run-node", json={"node_id": "node2", "source_execution_id": exec1_id}, headers=headers)
    assert r2.status_code == 202
    exec2_id = r2.json()["data"]["execution_id"]
    data2 = _poll(client, exec2_id, headers)
    assert data2["status"] == "success"

    # Verify node1's output is preserved in the execution results
    assert "node1" in data2["results"]["outputs"]
    assert data2["results"]["outputs"]["node1"]["main"][0]["order_id"] == 42

    # Verify node2's output doubled order_id
    assert "node2" in data2["results"]["outputs"]
    assert data2["results"]["outputs"]["node2"]["main"][0]["doubled"] == 84

    # Verify trace contains node1 and node2, and node2's inputs show node1's real output
    step1 = next((s for s in data2["trace"] if s["node_id"] == "node1"), None)
    step2 = next((s for s in data2["trace"] if s["node_id"] == "node2"), None)
    assert step1 is not None, "Previous node must be preserved in trace"
    assert step2 is not None, "Running node must be in trace"
    assert step2["inputs"][0]["order_id"] == 42, "Running node inputs must show previous node output"
    assert data2["node_statuses"]["node1"] == "success"
    assert data2["node_statuses"]["node2"] == "success"


def test_get_execution_flamegraph(client):
    headers = _setup(client)
    client.post("/api/workflows", json=WF_OK, headers=headers)
    resp = client.post("/api/workflows/wf_1/run", json={"data": {"name": "Ada"}}, headers=headers)
    assert resp.status_code == 202
    execution_id = resp.json()["data"]["execution_id"]

    _poll(client, execution_id, headers)
    fg_resp = client.get(f"/api/executions/{execution_id}/flamegraph", headers=headers)
    assert fg_resp.status_code == 200
    fg_data = fg_resp.json()["data"]
    assert "total_duration_ms" in fg_data
    assert "spans" in fg_data
    assert fg_data["step_count"] >= 1


def test_execution_error_types_are_scoped_and_counted(client):
    owner = register(client, email="error_types_owner@example.com")
    headers = auth_headers(owner["token"])
    other = register(client, email="error_types_other@example.com")
    other_headers = auth_headers(other["token"])
    client.post("/api/workflows", json=make_workflow("wf_error_scope"), headers=headers)
    client.post(
        "/api/workflows",
        json=make_workflow("wf_error_other"),
        headers=other_headers,
    )

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import Execution

    now = datetime.now(UTC)
    with get_session() as db:
        for index, error_type in enumerate(("AUTH_ERROR", "AUTH_ERROR", "NETWORK_ERROR")):
            db.add(
                Execution(
                    id=f"exec_error_scope_{index}",
                    workflow_id="wf_error_scope",
                    user_id=owner["user"]["id"],
                    workflow_version=1,
                    workflow_data={"id": "wf_error_scope", "nodes": [], "connections": []},
                    trigger="manual",
                    status="failed",
                    error_type=error_type,
                    started_at=now - timedelta(minutes=index),
                )
            )
        db.add(
            Execution(
                id="exec_error_other",
                workflow_id="wf_error_other",
                user_id=other["user"]["id"],
                workflow_version=1,
                workflow_data={"id": "wf_error_other", "nodes": [], "connections": []},
                trigger="manual",
                status="failed",
                error_type="RATE_LIMIT",
                started_at=now,
            )
        )
        db.commit()

    rows = client.get("/api/executions/error-types", headers=headers).json()["data"]
    assert rows == [
        {"value": "AUTH_ERROR", "count": 2},
        {"value": "NETWORK_ERROR", "count": 1},
    ]


def test_execution_requests_focus_page(client):
    owner = register(client, email="requests_focus@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_requests_focus"), headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import ApiRequestTelemetry, Execution

    now = datetime.now(UTC)
    with get_session() as db:
        db.add(
            Execution(
                id="exec_requests_focus",
                workflow_id="wf_requests_focus",
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={"id": "wf_requests_focus", "nodes": [], "connections": []},
                trigger="manual",
                status="success",
                started_at=now,
            )
        )
        db.flush()
        for index in range(5):
            db.add(
                ApiRequestTelemetry(
                    id=f"req_focus_{index}",
                    execution_id="exec_requests_focus",
                    connector_name="hubspot",
                    http_method="GET",
                    endpoint_url=f"https://api.hubspot.test/v1/objects/{index}",
                    http_status_code=200,
                    request_timestamp=now + timedelta(seconds=index),
                    created_at=now + timedelta(seconds=index),
                )
            )
        db.commit()

    body = client.get(
        "/api/executions/exec_requests_focus/requests",
        params={"page": 1, "pageSize": 2, "request_id": "req_focus_4"},
        headers=headers,
    ).json()
    assert body["meta"] == {"page": 3, "pageSize": 2, "total": 5}
    assert [row["id"] for row in body["data"]] == ["req_focus_4"]

    unfocused = client.get(
        "/api/executions/exec_requests_focus/requests",
        params={"page": 2, "pageSize": 2},
        headers=headers,
    ).json()
    assert unfocused["meta"]["page"] == 2
    assert [row["id"] for row in unfocused["data"]] == ["req_focus_2", "req_focus_3"]


def test_execution_steps_hide_editor_only_fields_from_viewer(client):
    owner = register(client, email="steps_owner@example.com")
    viewer = register(client, email="steps_viewer@example.com")
    headers = auth_headers(owner["token"])
    viewer_headers = auth_headers(viewer["token"])
    client.post("/api/workflows", json=make_workflow("wf_steps_editor"), headers=headers)
    share = client.post(
        "/api/workflows/wf_steps_editor/shares",
        json={"email": "steps_viewer@example.com", "permission": "view"},
        headers=headers,
    )
    assert share.status_code == 201, share.text

    from datetime import UTC, datetime

    from app.db import get_session
    from app.models import Execution, ExecutionStep

    now = datetime.now(UTC)
    with get_session() as db:
        db.add(
            Execution(
                id="exec_steps_editor",
                workflow_id="wf_steps_editor",
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={"id": "wf_steps_editor", "nodes": [], "connections": []},
                trigger="manual",
                status="success",
                started_at=now,
            )
        )
        db.flush()
        db.add(
            ExecutionStep(
                id="step_editor_only",
                execution_id="exec_steps_editor",
                node_id="transform",
                node_type="set_data",
                sequence_number=1,
                status="success",
                started_at=now,
                inputs={"email": "ada@example.com"},
                outputs={"main": [{"greeting": "hi"}]},
                error_details={"debug": "owner only"},
            )
        )
        db.commit()

    owner_rows = client.get(
        "/api/executions/exec_steps_editor/steps", headers=headers
    ).json()["data"]
    assert owner_rows[0]["inputs"] == {"email": "ada@example.com"}
    assert owner_rows[0]["outputs"] == {"main": [{"greeting": "hi"}]}
    assert owner_rows[0]["metadata"] == {"debug": "owner only"}

    viewer_rows = client.get(
        "/api/executions/exec_steps_editor/steps", headers=viewer_headers
    ).json()["data"]
    assert viewer_rows[0]["node_id"] == "transform"
    assert viewer_rows[0]["status"] == "success"
    assert viewer_rows[0]["inputs"] is None
    assert viewer_rows[0]["outputs"] is None
    assert viewer_rows[0]["metadata"] is None


def test_execution_retry_history_ordered_by_attempt(client):
    owner = register(client, email="retry_history@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_retry_history"), headers=headers)

    from datetime import UTC, datetime

    from app.db import get_session
    from app.models import Execution, ExecutionRetryHistory

    now = datetime.now(UTC)
    with get_session() as db:
        for execution_id in (
            "exec_retry_history_parent",
            "exec_retry_history_1",
            "exec_retry_history_2",
        ):
            db.add(
                Execution(
                    id=execution_id,
                    workflow_id="wf_retry_history",
                    user_id=owner["user"]["id"],
                    workflow_version=1,
                    workflow_data={"id": "wf_retry_history", "nodes": [], "connections": []},
                    trigger="manual",
                    status="failed",
                    started_at=now,
                )
            )
        db.flush()
        db.add_all(
            [
                ExecutionRetryHistory(
                    id="retry_history_attempt_2",
                    original_execution_id="exec_retry_history_parent",
                    retry_execution_id="exec_retry_history_2",
                    attempt_number=2,
                    retry_trigger="manual",
                    retry_reason="second try",
                    status="success",
                    initiated_by_user_id=owner["user"]["id"],
                    created_at=now,
                ),
                ExecutionRetryHistory(
                    id="retry_history_attempt_1",
                    original_execution_id="exec_retry_history_parent",
                    retry_execution_id="exec_retry_history_1",
                    attempt_number=1,
                    retry_trigger="manual",
                    retry_reason="first try",
                    status="failed",
                    initiated_by_user_id=owner["user"]["id"],
                    created_at=now,
                ),
            ]
        )
        db.commit()

    rows = client.get(
        "/api/executions/exec_retry_history_parent/retries", headers=headers
    ).json()["data"]
    assert [row["attempt_number"] for row in rows] == [1, 2]
    assert rows[0]["execution_id"] == "exec_retry_history_1"
    assert rows[0]["original_execution_id"] == "exec_retry_history_parent"
    assert rows[0]["triggered_by"] == owner["user"]["id"]
    assert rows[0]["retry_reason"] == "first try"

    from_retry = client.get(
        "/api/executions/exec_retry_history_1/retries", headers=headers
    ).json()["data"]
    assert [row["id"] for row in from_retry] == ["retry_history_attempt_1"]


def test_execution_export_truncates_at_limit(client, monkeypatch):
    monkeypatch.setattr("app.api.executions.EXPORT_ROW_LIMIT", 2)
    owner = register(client, email="export_limit@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_export_limit"), headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import Execution

    now = datetime.now(UTC)
    with get_session() as db:
        for index in range(3):
            db.add(
                Execution(
                    id=f"exec_export_limit_{index}",
                    workflow_id="wf_export_limit",
                    user_id=owner["user"]["id"],
                    workflow_version=1,
                    workflow_data={"id": "wf_export_limit", "nodes": [], "connections": []},
                    trigger="manual",
                    status="success",
                    started_at=now - timedelta(minutes=index),
                )
            )
        db.commit()

    resp = client.get("/api/executions/export", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["x-export-truncated"] == "true"
    assert resp.headers["x-export-limit"] == "2"
    lines = resp.text.strip().splitlines()
    assert len(lines) == 3  # header + two newest rows
    assert "exec_export_limit_0" in lines[1]
    assert "exec_export_limit_1" in lines[2]
    assert "exec_export_limit_2" not in resp.text


def test_workflow_step_data_includes_live_running_steps(client):
    """Running executions stream step data before the terminal step row exists."""
    owner = register(client, email="step_data_live_owner@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_live_step"), headers=headers)

    from datetime import UTC, datetime

    from app.db import get_session
    from app.models import Execution, ExecutionEvent

    now = datetime.now(UTC)
    with get_session() as db:
        db.add(Execution(
            id="exec_live_step",
            workflow_id="wf_live_step",
            user_id=owner["user"]["id"],
            workflow_version=1,
            workflow_data={"id": "wf_live_step", "nodes": [], "connections": []},
            trigger="manual",
            status="running",
            started_at=now,
        ))
        db.flush()
        db.add(ExecutionEvent(
            execution_id="exec_live_step",
            seq=1,
            event="node.step",
            node_id="transform",
            status="success",
            payload={
                "step_id": "live_step_1",
                "node_id": "transform",
                "node_type": "set_data",
                "status": "success",
                "started_at": now.isoformat(),
                "duration_ms": 12.5,
                "inputs": {"main": [{"in": 1}]},
                "outputs": {"main": [{"out": 2}]},
            },
        ))
        db.commit()

    availability = client.get(
        "/api/workflows/wf_live_step/step-data", headers=headers
    ).json()["data"]
    assert availability["nodes"].get("transform", 0) >= 1

    body = client.get(
        "/api/workflows/wf_live_step/step-data",
        params={"node_id": "transform"},
        headers=headers,
    ).json()
    runs = body["data"]["runs"]
    assert runs
    assert runs[0]["live"] is True
    assert runs[0]["execution_id"] == "exec_live_step"
    assert runs[0]["step"]["outputs"]["main"][0]["out"] == 2


def test_workflow_step_data_returns_all_loop_request_transactions(client):
    """A loop's HTTP node exposes every request as a separate transaction."""
    owner = register(client, email="step_data_loop_owner@example.com")
    headers = auth_headers(owner["token"])
    workflow = {
        "id": "wf_loop_requests",
        "name": "Loop requests",
        "nodes": [
            {"id": "http_request_1", "type": "http_request", "parameters": {}},
        ],
        "connections": [],
        "settings": {},
    }
    client.post("/api/workflows", json=workflow, headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import ApiRequestTelemetry, Execution, ExecutionStep

    now = datetime.now(UTC)
    with get_session() as db:
        db.add(Execution(
            id="exec_loop_requests",
            workflow_id="wf_loop_requests",
            user_id=owner["user"]["id"],
            workflow_version=1,
            workflow_data=workflow,
            trigger="manual",
            status="success",
            started_at=now,
        ))
        db.flush()
        db.add(ExecutionStep(
            id="step_loop_http",
            execution_id="exec_loop_requests",
            node_id="http_request_1",
            node_type="http_request",
            sequence_number=1,
            status="success",
            started_at=now,
            outputs={"main": [{"statusCode": 201}]},
        ))
        for index in range(100):
            db.add(ApiRequestTelemetry(
                id=f"req_loop_{index:03d}",
                execution_id="exec_loop_requests",
                step_id="step_loop_http",
                # Telemetry stores the node type, while the UI asks for the
                # node id (`http_request_1`). Both must match.
                node_id="http_request",
                http_method="POST",
                endpoint_url="https://api.example.test/push",
                http_status_code=201,
                request_payload={"index": index},
                response_payload={"status": "201"},
                created_at=now + timedelta(milliseconds=index),
            ))
        db.commit()

    body = client.get(
        "/api/workflows/wf_loop_requests/step-data",
        params={
            "node_id": "http_request_1",
            "request_limit": "200",
            "include_payload": "false",
        },
        headers=headers,
    ).json()["data"]
    runs = body["runs"]
    assert len(runs) == 100
    assert {run["request_id"] for run in runs} == {
        f"req_loop_{index:03d}" for index in range(100)
    }
    assert all(run["payload_loaded"] is True for run in runs)
    newest = runs[0]
    assert newest["requests"][0]["request_payload"] == {"index": 99}
    assert newest["requests"][0]["response_payload"] == {"status": "201"}


def test_workflow_step_data_expands_loop_iterations(client):
    """The Loop node lists one transaction per iteration, not one per run."""
    owner = register(client, email="step_data_loop_items_owner@example.com")
    headers = auth_headers(owner["token"])
    workflow = {
        "id": "wf_loop_items",
        "name": "Loop items",
        "nodes": [
            {"id": "loop_over_items_1", "type": "loop_over_items", "parameters": {}},
        ],
        "connections": [],
        "settings": {},
    }
    client.post("/api/workflows", json=workflow, headers=headers)

    from datetime import UTC, datetime

    from app.db import get_session
    from app.models import Execution, ExecutionStep

    now = datetime.now(UTC)
    items = [{"index": index} for index in range(100)]
    with get_session() as db:
        db.add(Execution(
            id="exec_loop_items",
            workflow_id="wf_loop_items",
            user_id=owner["user"]["id"],
            workflow_version=1,
            workflow_data=workflow,
            trigger="manual",
            status="success",
            started_at=now,
            results={"outputs": {"loop_over_items_1": {
                "main": items,
                "loop": items,
                "done": items,
            }}},
        ))
        db.flush()
        db.add(ExecutionStep(
            id="step_loop_items",
            execution_id="exec_loop_items",
            node_id="loop_over_items_1",
            node_type="loop_over_items",
            sequence_number=1,
            status="success",
            started_at=now,
            # The telemetry preview is capped; the endpoint must use the
            # full execution result to expand all 100 iterations.
            outputs={"main": items[:10]},
        ))
        db.commit()

    first = client.get(
        "/api/workflows/wf_loop_items/step-data",
        params={
            "node_id": "loop_over_items_1",
            "request_limit": "50",
            "offset": "0",
            "include_payload": "false",
        },
        headers=headers,
    ).json()
    first_runs = first["data"]["runs"]
    assert len(first_runs) == 50
    assert first["meta"]["total"] == 100
    assert first["meta"]["offset"] == 0
    assert first["meta"]["has_more"] is True
    assert first_runs[0]["step"]["outputs"]["main"][0] == {"index": 0}

    second = client.get(
        "/api/workflows/wf_loop_items/step-data",
        params={
            "node_id": "loop_over_items_1",
            "request_limit": "50",
            "offset": "50",
            "include_payload": "false",
        },
        headers=headers,
    ).json()
    second_runs = second["data"]["runs"]
    assert len(second_runs) == 50
    assert second["meta"]["has_more"] is False
    assert second_runs[0]["step"]["outputs"]["main"][0] == {"index": 50}
    assert second_runs[-1]["step"]["outputs"]["main"][0] == {"index": 99}
    assert len({run["id"] for run in first_runs + second_runs}) == 100
    assert all(run["payload_loaded"] is True for run in first_runs + second_runs)


def test_workflow_step_data_fast_list_and_single_run_detail(client):
    """The inspector opens from a payload-free list, then fetches one run."""
    owner = register(client, email="step_data_fast_owner@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_step_fast"), headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import Execution, ExecutionStep

    now = datetime.now(UTC)
    with get_session() as db:
        for index in range(2):
            execution_id = f"exec_step_fast_{index}"
            db.add(Execution(
                id=execution_id,
                workflow_id="wf_step_fast",
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={"id": "wf_step_fast", "nodes": [], "connections": []},
                trigger="manual",
                status="success",
                started_at=now + timedelta(seconds=index),
            ))
            db.flush()
            for sequence, marker in ((1, "old"), (2, "new")):
                db.add(ExecutionStep(
                    id=f"step_fast_{index}_{sequence}",
                    execution_id=execution_id,
                    node_id="transform",
                    node_type="set_data",
                    sequence_number=sequence,
                    status="success",
                    started_at=now + timedelta(seconds=index),
                    inputs={"sequence": sequence},
                    outputs={"main": [{"marker": marker}]},
                ))
        db.commit()

    fast = client.get(
        "/api/workflows/wf_step_fast/step-data",
        params={"node_id": "transform", "include_payload": "false"},
        headers=headers,
    ).json()["data"]["runs"]
    assert len(fast) == 2
    assert all(run["payload_loaded"] is False for run in fast)
    assert all(run["step"]["inputs"] is None for run in fast)

    latest_execution = fast[0]["execution_id"]
    detail = client.get(
        "/api/workflows/wf_step_fast/step-data",
        params={
            "node_id": "transform",
            "execution_id": latest_execution,
            "include_payload": "true",
        },
        headers=headers,
    ).json()["data"]["runs"]
    assert len(detail) == 1
    assert detail[0]["payload_loaded"] is True
    assert detail[0]["step"]["inputs"]["sequence"] == 2
    assert detail[0]["step"]["outputs"]["main"][0]["marker"] == "new"


def test_workflow_step_data_returns_last_ten_runs_with_requests(client):
    owner = register(client, email="step_data_owner@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_step_data"), headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import ApiRequestTelemetry, Execution, ExecutionStep

    now = datetime.now(UTC)
    with get_session() as db:
        for index in range(12):
            execution_id = f"exec_step_data_{index}"
            db.add(
                Execution(
                    id=execution_id,
                    workflow_id="wf_step_data",
                    user_id=owner["user"]["id"],
                    workflow_version=1,
                    workflow_data={"id": "wf_step_data", "nodes": [], "connections": []},
                    trigger="manual",
                    status="success",
                    started_at=now + timedelta(seconds=index),
                )
            )
            db.flush()
            db.add(
                ExecutionStep(
                    id=f"step_data_{index}",
                    execution_id=execution_id,
                    node_id="transform",
                    node_type="set_data",
                    sequence_number=1,
                    status="success",
                    started_at=now + timedelta(seconds=index),
                    inputs={"index": index},
                    outputs={"main": [{"index": index}]},
                )
            )
            db.add(
                ApiRequestTelemetry(
                    id=f"req_step_data_{index}",
                    execution_id=execution_id,
                    step_id=f"step_data_{index}",
                    node_id="transform",
                    http_method="GET",
                    endpoint_url=f"https://api.example.test/items/{index}",
                    http_status_code=200,
                    request_headers={"Authorization": "Bearer super-secret"},
                    request_payload={"token": "super-secret"},
                    response_payload={"ok": True, "index": index},
                    created_at=now + timedelta(seconds=index),
                )
            )
        db.commit()

    availability = client.get(
        "/api/workflows/wf_step_data/step-data", headers=headers
    ).json()["data"]
    assert availability["nodes"] == {"transform": 12}

    body = client.get(
        "/api/workflows/wf_step_data/step-data",
        params={"node_id": "transform"},
        headers=headers,
    ).json()
    assert body["meta"] == {
        "total": 12,
        "offset": 0,
        "limit": 10,
        "has_more": True,
    }
    runs = body["data"]["runs"]
    assert len(runs) == 10
    assert runs[0]["execution_id"] == "exec_step_data_11"
    assert runs[-1]["execution_id"] == "exec_step_data_2"

    latest = runs[0]
    assert latest["status"] == "success"
    assert latest["step"]["inputs"] == {"index": 11}
    assert latest["step"]["outputs"] == {"main": [{"index": 11}]}
    assert latest["requests"][0]["response_payload"] == {"ok": True, "index": 11}
    # Secrets are masked before leaving the API.
    assert latest["requests"][0]["request_headers"]["Authorization"] == "••••••••"
    assert latest["requests"][0]["request_payload"]["token"] == "••••••••"


def test_execution_transaction_groups_steps_and_requests(client):
    owner = register(client, email="transaction_owner@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_transaction"), headers=headers)

    from datetime import UTC, datetime

    from app.db import get_session
    from app.models import ApiRequestTelemetry, Execution

    now = datetime.now(UTC)
    trace = [
        {
            "node_id": "trigger",
            "node_type": "manual_trigger",
            "status": "success",
            "started_at": now.isoformat(),
            "duration_ms": 2,
            "inputs": [{}],
            "outputs": {"main": [{}]},
        },
        {
            "node_id": "transform",
            "node_type": "set_data",
            "status": "success",
            "started_at": now.isoformat(),
            "duration_ms": 12,
            "inputs": {"main": [{"index": 1}]},
            "outputs": {"main": [{"index": 1}]},
        },
        {
            "node_id": "transform",
            "node_type": "set_data",
            "status": "success",
            "started_at": now.isoformat(),
            "duration_ms": 8,
            "inputs": {"main": [{"index": 2}]},
            "outputs": {"main": [{"index": 2}]},
        },
    ]
    with get_session() as db:
        db.add(
            Execution(
                id="exec_transaction",
                workflow_id="wf_transaction",
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={
                    "id": "wf_transaction",
                    "nodes": [
                        {"id": "trigger", "type": "manual_trigger", "name": "Manual Trigger", "parameters": {}},
                        {"id": "transform", "type": "set_data", "name": "Set Data", "parameters": {"fields": {"a": 1}}},
                    ],
                    "connections": [],
                },
                trigger="manual",
                status="success",
                started_at=now,
                trace=trace,
                results={"inputs": {}, "outputs": {"transform": {"main": [{"index": 1}, {"index": 2}]}}},
            )
        )
        db.add(
            ApiRequestTelemetry(
                id="req_transaction",
                execution_id="exec_transaction",
                node_id="transform",
                http_method="POST",
                endpoint_url="https://api.example.test/records",
                http_status_code=201,
                request_headers={"Authorization": "Bearer secret"},
                request_payload={"index": 1},
                response_payload={"ok": True},
                created_at=now,
            )
        )
        db.commit()

    body = client.get(
        "/api/executions/exec_transaction/transaction", headers=headers
    ).json()["data"]
    assert body["execution_id"] == "exec_transaction"
    assert [s["node_id"] for s in body["steps"]] == ["trigger", "transform"]

    transform = body["steps"][1]
    assert transform["name"] == "Set Data"
    assert transform["iterations"] == 2
    assert transform["duration_ms"] == 20
    assert transform["request_count"] == 1
    assert transform["parameters"] == {"fields": {"a": 1}}
    assert transform["outputs"] == {"main": [{"index": 1}, {"index": 2}]}
    assert transform["requests"][0]["http_status_code"] == 201
    assert transform["requests"][0]["request_headers"]["Authorization"] == "••••••••"


def test_execution_transactions_list_and_detail_metadata(client):
    owner = register(client, email="txn_list_owner@example.com")
    headers = auth_headers(owner["token"])
    client.post("/api/workflows", json=make_workflow("wf_txn_list"), headers=headers)

    from datetime import UTC, datetime, timedelta

    from app.db import get_session
    from app.models import ApiRequestTelemetry, Execution, ExecutionStep

    now = datetime.now(UTC)
    with get_session() as db:
        db.add(
            Execution(
                id="exec_txn_list",
                workflow_id="wf_txn_list",
                user_id=owner["user"]["id"],
                workflow_version=1,
                workflow_data={
                    "id": "wf_txn_list",
                    "nodes": [
                        {"id": "transform", "type": "set_data", "name": "Transform Records"},
                    ],
                    "connections": [],
                },
                trigger="manual",
                status="success",
                started_at=now,
                finished_at=now + timedelta(seconds=3),
                duration_ms=3000,
            )
        )
        db.flush()
        db.add(
            ExecutionStep(
                id="step_txn_list",
                execution_id="exec_txn_list",
                node_id="transform",
                node_type="set_data",
                sequence_number=1,
                status="success",
                started_at=now,
                outputs={"main": [{"ok": True}]},
            )
        )
        for index in range(3):
            db.add(
                ApiRequestTelemetry(
                    id=f"req_txn_list_{index}",
                    execution_id="exec_txn_list",
                    step_id="step_txn_list",
                    node_id="transform",
                    http_method="DELETE",
                    endpoint_url=f"https://api.example.test/records/{index}",
                    http_status_code=204,
                    duration_ms=100 + index,
                    created_at=now + timedelta(seconds=index),
                )
            )
        db.commit()

    body = client.get(
        "/api/executions/exec_txn_list/transactions",
        params={"page": 1, "pageSize": 2},
        headers=headers,
    ).json()
    assert body["meta"]["total"] == 3
    assert body["meta"]["page"] == 1
    assert body["meta"]["pageSize"] == 2
    assert body["meta"]["execution"]["id"] == "exec_txn_list"
    assert body["meta"]["nodes"][0]["node_id"] == "transform"
    assert body["meta"]["nodes"][0]["count"] == 3
    rows = body["data"]
    assert [row["id"] for row in rows] == ["req_txn_list_0", "req_txn_list_1"]
    assert rows[0]["transaction_number"] == 1
    assert rows[0]["node_name"] == "Transform Records"
    assert rows[0]["status"] == "success"

    page_two = client.get(
        "/api/executions/exec_txn_list/transactions",
        params={"page": 2, "pageSize": 2},
        headers=headers,
    ).json()["data"]
    assert [row["id"] for row in page_two] == ["req_txn_list_2"]
    assert page_two[0]["transaction_number"] == 3

    detail = client.get(
        "/api/executions/exec_txn_list/requests/req_txn_list_1", headers=headers
    ).json()["data"]
    assert detail["node_name"] == "Transform Records"
    assert detail["step_status"] == "success"
    assert detail["execution"]["id"] == "exec_txn_list"


def test_run_node_ignores_unrelated_incomplete_http_node(client):
    """Single-step run-node must validate only the target node, not draft peers."""
    headers = _setup(client)
    wf = {
        "id": "wf_partial_draft",
        "name": "Partial Draft",
        "nodes": [
            {"id": "trigger", "type": "manual_trigger", "parameters": {}},
            {
                "id": "code_1",
                "type": "code",
                "parameters": {"language": "javascript", "code": "return [{ ok: true }];"},
            },
            {
                "id": "http_incomplete",
                "type": "http_request",
                "parameters": {"method": "GET", "url": ""},
            },
        ],
        "connections": [],
        "settings": {},
    }
    assert client.post("/api/workflows", json=wf, headers=headers).status_code == 201
    resp = client.post("/api/workflows/wf_partial_draft/run-node", json={"node_id": "code_1"}, headers=headers)
    assert resp.status_code == 202, resp.text
    exec_data = _poll(client, resp.json()["data"]["execution_id"], headers)
    assert exec_data["status"] == "success"
    assert exec_data["node_statuses"]["code_1"] == "success"


def test_telemetry_preserves_http_200_on_unrelated_node_failure():
    """HTTP Telemetry must reflect observed GET 200 rather than guessing POST 400 when another node fails."""
    from app.services.telemetry_service import extract_execution_flow_metadata

    wf = {
        "id": "wf_tel_err",
        "name": "Lead Pipeline",
        "nodes": [
            {"id": "manual_1", "type": "manual_trigger", "parameters": {}},
            {"id": "if_1", "type": "if_condition", "parameters": {}},
            {"id": "http_1", "type": "http_request", "parameters": {"method": "GET", "url": "https://api.example.com/health"}},
        ],
        "connections": [],
    }
    trace = [
        {"node_id": "manual_1", "node_type": "manual_trigger", "status": "success", "outputs": {"main": [{}]}},
        {"node_id": "if_1", "node_type": "if_condition", "status": "error", "error": {"message": "Bad expression"}},
        {"node_id": "http_1", "node_type": "http_request", "status": "success", "outputs": {"main": [{"status": 200, "body": {"ok": True}}]}},
    ]
    meta = extract_execution_flow_metadata(
        wf,
        trigger="manual",
        trace=trace,
        error={"node_id": "if_1", "message": "Bad expression"},
        status="failed",
        workflow_name="Lead Pipeline",
    )
    assert meta["http_method"] == "GET"
    assert meta["http_status_code"] == 200


def test_get_execution_hydrates_live_trace_while_running(client):
    """Polling GET /api/executions/{id} while running must surface completed step events."""
    from app.db import get_session
    from app.models import Execution, ExecutionEvent

    headers = _setup(client)
    assert client.post("/api/workflows", json=WF_OK, headers=headers).status_code == 201

    with get_session() as db:
        db.merge(Execution(
            id="exec_running_live_trace",
            workflow_id=WF_OK["id"],
            user_id=1,
            workflow_version=1,
            workflow_data=WF_OK,
            status="running",
            trigger="manual",
            node_statuses={},
            trace=[],
        ))
        db.add(ExecutionEvent(
            execution_id="exec_running_live_trace",
            seq=1,
            event="node.step",
            node_id="trigger",
            status="success",
            payload={
                "step_id": "stp_1_trigger",
                "node_id": "trigger",
                "node_type": "manual_trigger",
                "status": "success",
                "duration_ms": 1.0,
                "outputs": {"main": [{"ok": True}]},
            },
        ))
        db.add(ExecutionEvent(
            execution_id="exec_running_live_trace",
            seq=2,
            event="node.started",
            node_id="transform",
            status="running",
            payload=None,
        ))
        db.commit()

    resp = client.get("/api/executions/exec_running_live_trace", headers=headers)
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["status"] == "running"
    assert len(body["trace"]) == 1
    assert body["trace"][0]["step_id"] == "stp_1_trigger"
    assert body["node_statuses"] == {"trigger": "success", "transform": "running"}
