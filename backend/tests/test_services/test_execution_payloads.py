"""Tests for chunked, paged execution node payload storage."""

from __future__ import annotations

from app.objectstore.local import LocalObjectStore
from app.services import execution_payloads as payloads


def _records(count: int) -> dict:
    return {
        "main": [
            {"id": i, "name": f"Record {i}", "blob": "x" * 720, "api_key": "hidden"}
            for i in range(count)
        ]
    }


def test_chunked_payloads_metadata_paging_search_and_dedupe(tmp_path, monkeypatch):
    store = LocalObjectStore(base_path=str(tmp_path))
    monkeypatch.setattr(payloads, "get_object_store", lambda: store)

    output = _records(350)
    first = payloads.store_node_output(
        "exec_chunk_a", "node_1", output, allow_chunked=True, force_chunked=True
    )
    assert first["chunked"] is True

    meta = payloads.get_node_output_meta("exec_chunk_a", "node_1")
    assert meta is not None
    assert meta["chunked"] is True
    assert meta["paths"][0]["path"] == "/main"
    assert meta["paths"][0]["count"] == 350
    assert meta["paths"][0]["columns"] == ["id", "name", "blob", "api_key"]

    page = payloads.get_node_output_page(
        "exec_chunk_a", "node_1", path="/main", offset=300, limit=100
    )
    assert page is not None
    assert [item["id"] for item in page.items] == list(range(300, 350))
    assert page.total == 350
    assert page.has_more is False
    assert page.next_offset is None

    found = payloads.get_node_output_page(
        "exec_chunk_a", "node_1", path="/main", offset=0, limit=20, search="Record 349"
    )
    assert found is not None
    assert found.total == 1
    assert found.items[0]["id"] == 349

    assert payloads.load_node_output("exec_chunk_a", "node_1") == output
    payload_keys = store.list_keys("execution_node_outputs/")
    assert any(key.endswith(".manifest.json") for key in payload_keys)
    assert not any(key.endswith(".json") and not key.endswith(".manifest.json") for key in payload_keys)

    # Identical outputs reuse content-addressed chunks across executions.
    second = payloads.store_node_output(
        "exec_chunk_b", "node_1", output, allow_chunked=True, force_chunked=True
    )
    assert second["chunked"] is True
    manifest_a = payloads._read_manifest("exec_chunk_a", "node_1") or {}
    manifest_b = payloads._read_manifest("exec_chunk_b", "node_1") or {}
    chunks_a = [c["key"] for c in manifest_a["paths"][0]["chunks"]]
    chunks_b = [c["key"] for c in manifest_b["paths"][0]["chunks"]]
    assert chunks_a == chunks_b
    assert len(store.list_keys(payloads.CHUNK_PREFIX)) == len(chunks_a)

    # Deleting manifests leaves shared chunks until GC; deleting both makes
    # them collectable.
    payloads.delete_node_output_payload("exec_chunk_a", "node_1")
    payloads.delete_node_output_payload("exec_chunk_b", "node_1")
    gc = payloads.gc_unreferenced_chunks(apply=False)
    assert gc["unreferenced"] == len(chunks_a)
    payloads.gc_unreferenced_chunks(apply=True)
    assert store.list_keys(payloads.CHUNK_PREFIX) == []


def test_legacy_monolithic_payload_is_lazily_converted(tmp_path, monkeypatch):
    store = LocalObjectStore(base_path=str(tmp_path))
    monkeypatch.setattr(payloads, "get_object_store", lambda: store)

    output = _records(180)
    wrote = payloads.store_node_output(
        "exec_legacy", "node_1", output, allow_chunked=False
    )
    assert wrote["chunked"] is False
    keys_before = store.list_keys("execution_node_outputs/")
    assert len(keys_before) == 1 and keys_before[0].endswith(".json")

    meta = payloads.get_node_output_meta("exec_legacy", "node_1")
    assert meta is not None
    assert meta["paths"][0]["count"] == 180
    keys_after = store.list_keys("execution_node_outputs/")
    assert any(key.endswith(".manifest.json") for key in keys_after)
    assert not any(
        key.endswith(".json") and not key.endswith(".manifest.json")
        for key in keys_after
    )
    assert payloads.load_node_output("exec_legacy", "node_1") == output
