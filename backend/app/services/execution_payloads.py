"""Chunked, paged execution node-output storage.

Large node outputs used to be one monolithic JSON object in the object
store. That works for the engine (replay/hydration) but makes the API/UI
unusable when a browser asks to inspect an 80 MB output.

This module stores oversized outputs as:

- a small manifest (``*.manifest.json``) containing a skeleton JSON tree,
  chunk path metadata, total sizes and item counts;
- immutable content-addressed gzip chunks of large arrays
  (``execution_payload_chunks/{sha256}.json.gz``);
- per-array JSON-Pointer metadata so pages can be fetched without decoding
  the rest of the payload.

Legacy monolithic objects (``*.json``) remain readable. When paged metadata
is requested for a legacy object it is lazily converted to the manifest +
chunk layout, which also enables cross-execution chunk deduplication.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import logging
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Callable, Iterator

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.objectstore.factory import get_object_store

logger = logging.getLogger("execution_payloads")

PAYLOAD_FORMAT = "flowsmith.chunked-json.v1"
MANIFEST_VERSION = 1

# Outputs above this size are chunked by the engine/compactor.
CHUNKED_PAYLOAD_THRESHOLD_BYTES = 2_000_000
# Arrays above the API preview cap (10 items) are split into chunks so any
# preview-truncated array can be paged without decoding the full payload.
CHUNK_MIN_ITEMS = 11
# Target raw size / item cap per gzip chunk.
CHUNK_TARGET_BYTES = 512 * 1024
CHUNK_MAX_ITEMS = 200

CHUNK_PREFIX = "execution_payload_chunks/"
_MANIFEST_SUFFIX = ".manifest.json"
_MONOLITHIC_SUFFIX = ".json"
_CHUNK_REF_KEY = "__flowsmith_chunk_ref__"
_CHUNK_COUNT_KEY = "__flowsmith_chunk_count__"

_locks_guard = threading.Lock()
_locks: dict[tuple[str, str], threading.RLock] = {}


def _key_lock(execution_id: str, node_id: str) -> threading.RLock:
    key = (execution_id, node_id)
    with _locks_guard:
        lock = _locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _locks[key] = lock
        return lock


def _safe_exec_hash(execution_id: str) -> str:
    return hashlib.sha256(execution_id.encode("utf-8")).hexdigest()[:24]


def _safe_node_hash(node_id: str) -> str:
    return hashlib.sha256(node_id.encode("utf-8")).hexdigest()


def _payload_base_key(execution_id: str, node_id: str) -> str:
    return (
        f"execution_node_outputs/{_safe_exec_hash(execution_id)}/"
        f"{_safe_node_hash(node_id)}"
    )


def node_output_storage_prefix(execution_id: str) -> str:
    """Object-store prefix containing one execution's node output payloads."""
    return f"execution_node_outputs/{_safe_exec_hash(execution_id)}/"


def _monolithic_key(execution_id: str, node_id: str) -> str:
    return f"{_payload_base_key(execution_id, node_id)}{_MONOLITHIC_SUFFIX}"


def _manifest_key(execution_id: str, node_id: str) -> str:
    return f"{_payload_base_key(execution_id, node_id)}{_MANIFEST_SUFFIX}"


def _chunk_key(digest: str) -> str:
    return f"{CHUNK_PREFIX}{digest}.json.gz"


def _encode_json(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str).encode(
        "utf-8"
    )


def _pointer_token(token: str | int) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _join_pointer(pointer: str, token: str | int) -> str:
    return f"{pointer}/{_pointer_token(token)}"


def _read_manifest(execution_id: str, node_id: str) -> dict[str, Any] | None:
    store = get_object_store()
    try:
        raw = store.get(_manifest_key(execution_id, node_id))
    except FileNotFoundError:
        return None
    except Exception:
        logger.warning(
            "could not read payload manifest execution=%s node=%s",
            execution_id,
            node_id,
            exc_info=True,
        )
        return None
    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        logger.warning(
            "invalid payload manifest execution=%s node=%s", execution_id, node_id
        )
        return None
    if not isinstance(manifest, dict) or manifest.get("format") != PAYLOAD_FORMAT:
        return None
    return manifest


def _is_chunk_ref(value: Any) -> bool:
    return (
        isinstance(value, dict)
        and _CHUNK_REF_KEY in value
        and _CHUNK_COUNT_KEY in value
        and len(value) == 2
    )


def _columns_for_items(items: list[Any]) -> tuple[list[str], str]:
    columns: list[str] = []
    seen: set[str] = set()
    is_object = False
    for item in items[:25]:
        if isinstance(item, dict):
            is_object = True
            for key in item.keys():
                key_s = str(key)
                if key_s not in seen:
                    seen.add(key_s)
                    columns.append(key_s)
                    if len(columns) >= 60:
                        break
        if len(columns) >= 60:
            break
    if not columns:
        first = items[0] if items else None
        if isinstance(first, list):
            return [], "array"
        if isinstance(first, dict):
            return [], "object"
        if isinstance(first, bool):
            return [], "boolean"
        if isinstance(first, (int, float)):
            return [], "number"
        if first is None:
            return [], "null"
        return [], "string"
    return columns, "object"


def _flush_chunk(
    store: Any,
    chunk_items: list[Any],
    *,
    raw_bytes_hint: int = 0,
) -> dict[str, Any]:
    raw = _encode_json(chunk_items)
    compressed = gzip.compress(raw, compresslevel=6, mtime=0)
    digest = hashlib.sha256(compressed).hexdigest()
    key = _chunk_key(digest)
    try:
        exists = store.exists(key)
    except Exception:
        exists = False
    if not exists:
        store.put(key, compressed, mime_type="application/gzip")
    return {
        "key": key,
        "count": len(chunk_items),
        "bytes": len(compressed),
        "raw_bytes": raw_bytes_hint or len(raw),
    }


def _write_array_chunks(store: Any, items: list[Any]) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    buf: list[Any] = []
    buf_bytes = 0
    for item in items:
        item_bytes = len(_encode_json(item))
        if buf and (
            buf_bytes + item_bytes > CHUNK_TARGET_BYTES
            or len(buf) >= CHUNK_MAX_ITEMS
        ):
            chunks.append(_flush_chunk(store, buf, raw_bytes_hint=buf_bytes))
            buf = []
            buf_bytes = 0
        buf.append(item)
        buf_bytes += item_bytes
    if buf:
        chunks.append(_flush_chunk(store, buf, raw_bytes_hint=buf_bytes))
    return chunks


def _build_chunked(
    store: Any,
    value: Any,
) -> tuple[Any, list[dict[str, Any]], dict[str, Any]]:
    """Split large arrays out of *value*.

    Returns ``(skeleton, paths, metadata)``. Only arrays at or above
    ``CHUNK_MIN_ITEMS`` are split; recursion stops inside a split array so
    each chunk remains a flat pageable list of items.
    """
    paths: list[dict[str, Any]] = []

    def walk(node: Any, pointer: str) -> Any:
        if isinstance(node, list):
            if len(node) >= CHUNK_MIN_ITEMS:
                chunks = _write_array_chunks(store, node)
                columns, item_type = _columns_for_items(node)
                entry = {
                    "path": pointer,
                    "count": len(node),
                    "chunks": chunks,
                    "columns": columns,
                    "item_type": item_type,
                }
                paths.append(entry)
                return {
                    _CHUNK_REF_KEY: pointer,
                    _CHUNK_COUNT_KEY: len(node),
                }
            return [walk(item, _join_pointer(pointer, idx)) for idx, item in enumerate(node)]
        if isinstance(node, dict):
            return {
                str(key): walk(child, _join_pointer(pointer, str(key)))
                for key, child in node.items()
            }
        return node

    skeleton = walk(value, "")
    meta = {
        "paths_count": len(paths),
        "root_chunked": isinstance(skeleton, dict) and _is_chunk_ref(skeleton),
    }
    return skeleton, paths, meta


def _decode_raw(raw: bytes) -> Any:
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        # Legacy callers wrote default=str JSON; try latin-1/json fallback.
        try:
            return json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            raise ValueError("Stored node output is not valid JSON.") from None


def store_node_output(
    execution_id: str,
    node_id: str,
    output: Any,
    *,
    encoded: bytes | None = None,
    allow_chunked: bool = True,
    force_chunked: bool = False,
) -> dict[str, Any]:
    """Persist a node output, chunking large payloads when enabled.

    ``force_chunked`` makes manifest/chunk storage mandatory even for small
    payloads (used when the paged UI explicitly opens an output). Returns a
    small descriptor with ``chunked``/``bytes``/``sha256``.
    """
    store = get_object_store()
    raw = encoded if encoded is not None else _encode_json(output)
    digest = hashlib.sha256(raw).hexdigest()
    with _key_lock(execution_id, node_id):
        use_chunks = force_chunked or (
            allow_chunked and len(raw) > CHUNKED_PAYLOAD_THRESHOLD_BYTES
        )
        if not use_chunks:
            try:
                store.delete(_manifest_key(execution_id, node_id))
            except Exception:
                pass
            store.put(
                _monolithic_key(execution_id, node_id),
                raw,
                mime_type="application/json",
            )
            return {"chunked": False, "bytes": len(raw), "sha256": digest}

        existing = _read_manifest(execution_id, node_id)
        if existing is not None and existing.get("sha256") == digest:
            return {
                "chunked": True,
                "bytes": existing.get("total_bytes", len(raw)),
                "sha256": digest,
            }

        value = _decode_raw(raw)
        skeleton, paths, meta = _build_chunked(store, value)
        manifest = {
            "version": MANIFEST_VERSION,
            "format": PAYLOAD_FORMAT,
            "created_at": datetime.now(UTC).isoformat(),
            "sha256": digest,
            "total_bytes": len(raw),
            "skeleton": skeleton,
            "paths": paths,
            "paths_count": meta["paths_count"],
        }
        store.put(
            _manifest_key(execution_id, node_id),
            json.dumps(manifest, ensure_ascii=False, separators=(",", ":")).encode(
                "utf-8"
            ),
            mime_type="application/json",
        )
        # Remove the legacy monolithic sidecar once the manifest is durable:
        # this frees space and lets chunk dedupe take effect immediately.
        try:
            store.delete(_monolithic_key(execution_id, node_id))
        except Exception:
            pass
        return {
            "chunked": True,
            "bytes": len(raw),
            "sha256": digest,
            "paths": len(paths),
            "chunks": sum(len(p["chunks"]) for p in paths),
        }


def ensure_manifest(
    execution_id: str,
    node_id: str,
    *,
    force_chunked: bool = False,
) -> dict[str, Any] | None:
    """Return the chunked manifest, lazily converting legacy objects."""
    manifest = _read_manifest(execution_id, node_id)
    if manifest is not None:
        return manifest
    with _key_lock(execution_id, node_id):
        manifest = _read_manifest(execution_id, node_id)
        if manifest is not None:
            return manifest
        store = get_object_store()
        try:
            raw = store.get(_monolithic_key(execution_id, node_id))
        except FileNotFoundError:
            return None
        try:
            store_node_output(
                execution_id,
                node_id,
                None,
                encoded=raw,
                allow_chunked=True,
                force_chunked=True,
            )
        except Exception:
            logger.warning(
                "failed to convert legacy node output to chunked payload execution=%s node=%s",
                execution_id,
                node_id,
                exc_info=True,
            )
            return None
        return _read_manifest(execution_id, node_id)


def _load_chunk(store: Any, chunk: dict[str, Any]) -> list[Any]:
    raw = store.get(chunk["key"])
    try:
        decompressed = gzip.decompress(raw)
    except OSError:
        decompressed = raw
    value = json.loads(decompressed.decode("utf-8"))
    if not isinstance(value, list):
        raise ValueError(f"Chunk {chunk['key']} is not a JSON array.")
    return value


def _path_map(manifest: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(entry.get("path", "")): entry
        for entry in manifest.get("paths") or []
        if isinstance(entry, dict)
    }


def _load_full_array(store: Any, entry: dict[str, Any]) -> list[Any]:
    items: list[Any] = []
    for chunk in entry.get("chunks") or []:
        items.extend(_load_chunk(store, chunk))
    return items


def load_node_output(execution_id: str, node_id: str) -> Any:
    """Load the complete node output (manifest/chunked or legacy monolithic)."""
    manifest = _read_manifest(execution_id, node_id)
    store = get_object_store()
    if manifest is not None:
        entries = _path_map(manifest)
        loaded: dict[str, list[Any]] = {}

        def hydrate(node: Any) -> Any:
            if _is_chunk_ref(node):
                path = str(node.get(_CHUNK_REF_KEY) or "")
                if path not in loaded:
                    entry = entries.get(path)
                    if entry is None:
                        raise FileNotFoundError(f"Payload path {path!r} is missing.")
                    loaded[path] = _load_full_array(store, entry)
                return loaded[path]
            if isinstance(node, dict):
                return {str(key): hydrate(child) for key, child in node.items()}
            if isinstance(node, list):
                return [hydrate(item) for item in node]
            return node

        return hydrate(manifest.get("skeleton"))
    raw = store.get(_monolithic_key(execution_id, node_id))
    return _decode_raw(raw)


def delete_node_output_payload(execution_id: str, node_id: str) -> bool:
    """Remove manifest/monolithic pointers for a node output.

    Content-addressed chunks are shared and are reclaimed by the retention
    garbage collector rather than deleted here.
    """
    store = get_object_store()
    removed = False
    for key in (
        _manifest_key(execution_id, node_id),
        _monolithic_key(execution_id, node_id),
    ):
        try:
            if store.delete(key):
                removed = True
        except Exception:
            pass
    return removed


def get_node_output_meta(execution_id: str, node_id: str) -> dict[str, Any] | None:
    manifest = ensure_manifest(execution_id, node_id, force_chunked=True)
    if manifest is None:
        return None
    paths = manifest.get("paths") or []
    path_meta = []
    for entry in sorted(paths, key=lambda e: int(e.get("count") or 0), reverse=True):
        path = str(entry.get("path", ""))
        path_meta.append(
            {
                "path": path,
                "label": path or "$",
                "count": int(entry.get("count") or 0),
                "columns": entry.get("columns") or [],
                "item_type": entry.get("item_type") or "unknown",
                "chunks": len(entry.get("chunks") or []),
            }
        )
    compressed_bytes = sum(
        int(chunk.get("bytes") or 0)
        for entry in paths
        for chunk in (entry.get("chunks") or [])
    )
    return {
        "execution_id": execution_id,
        "node_id": node_id,
        "chunked": bool(paths),
        "total_bytes": int(manifest.get("total_bytes") or 0),
        "compressed_bytes": compressed_bytes,
        "paths": path_meta,
    }


@dataclass
class PayloadPage:
    path: str
    items: list[Any]
    total: int
    offset: int
    limit: int
    has_more: bool
    next_offset: int | None
    columns: list[str]
    item_type: str


def _select_path(manifest: dict[str, Any], path: str) -> tuple[str, dict[str, Any]]:
    entries = _path_map(manifest)
    if not entries:
        raise KeyError("This output has no paginated arrays.")
    if path:
        entry = entries.get(path)
        if entry is None:
            raise KeyError(f"Output path {path!r} was not found.")
        return path, entry
    selected_path, entry = max(
        entries.items(), key=lambda item: int(item[1].get("count") or 0)
    )
    return selected_path, entry


def get_node_output_page(
    execution_id: str,
    node_id: str,
    *,
    path: str = "",
    offset: int = 0,
    limit: int = 50,
    search: str | None = None,
    item_transform: Callable[[Any], Any] | None = None,
) -> PayloadPage | None:
    manifest = ensure_manifest(execution_id, node_id, force_chunked=True)
    if manifest is None:
        return None
    selected_path, entry = _select_path(manifest, path)
    total = int(entry.get("count") or 0)
    offset = max(0, int(offset))
    limit = max(1, int(limit))
    store = get_object_store()
    query = (search or "").strip().lower()
    columns = list(entry.get("columns") or [])
    item_type = str(entry.get("item_type") or "unknown")

    if query:
        matches: list[Any] = []
        for chunk in entry.get("chunks") or []:
            for item in _load_chunk(store, chunk):
                value = item_transform(item) if item_transform else item
                try:
                    haystack = json.dumps(
                        value, ensure_ascii=False, separators=(",", ":"), default=str
                    ).lower()
                except Exception:
                    haystack = str(value).lower()
                if query in haystack:
                    matches.append(value)
        total = len(matches)
        page_items = matches[offset : offset + limit]
    else:
        page_items = []
        cursor = 0
        end = offset + limit
        for chunk in entry.get("chunks") or []:
            count = int(chunk.get("count") or 0)
            chunk_start, chunk_end = cursor, cursor + count
            cursor = chunk_end
            if chunk_end <= offset:
                continue
            if chunk_start >= end:
                break
            chunk_items = _load_chunk(store, chunk)
            local_start = max(0, offset - chunk_start)
            local_end = min(count, end - chunk_start)
            selected = chunk_items[local_start:local_end]
            if item_transform:
                selected = [item_transform(item) for item in selected]
            page_items.extend(selected)
            if len(page_items) >= limit:
                break
    returned_end = offset + len(page_items)
    has_more = returned_end < total
    return PayloadPage(
        path=selected_path,
        items=page_items,
        total=total,
        offset=offset,
        limit=limit,
        has_more=has_more,
        next_offset=returned_end if has_more else None,
        columns=columns,
        item_type=item_type,
    )


def iter_node_output_items(
    execution_id: str,
    node_id: str,
    *,
    path: str = "",
    item_transform: Callable[[Any], Any] | None = None,
) -> Iterator[Any]:
    """Yield redacted/transformed items for one chunked array path."""
    manifest = ensure_manifest(execution_id, node_id, force_chunked=True)
    if manifest is None:
        raise FileNotFoundError(execution_id)
    _, entry = _select_path(manifest, path)
    store = get_object_store()
    for chunk in entry.get("chunks") or []:
        for item in _load_chunk(store, chunk):
            yield item_transform(item) if item_transform else item


def iter_chunk_payloads(
    execution_id: str,
    node_id: str,
    *,
    path: str = "",
) -> tuple[dict[str, Any], Iterator[dict[str, Any]]]:
    """Return manifest path entry plus an iterator of raw chunks' item lists."""
    manifest = ensure_manifest(execution_id, node_id, force_chunked=True)
    if manifest is None:
        raise FileNotFoundError(execution_id)
    _, entry = _select_path(manifest, path)
    store = get_object_store()

    def iterator() -> Iterator[dict[str, Any]]:
        for chunk in entry.get("chunks") or []:
            yield {"items": _load_chunk(store, chunk), "chunk": chunk}

    return entry, iterator()


def prune_execution_payloads(
    db: Session,
    *,
    older_than_days: int,
    apply: bool = False,
    limit: int | None = None,
) -> dict[str, Any]:
    """Delete spilled object-store payloads for old terminal executions.

    Dry-run by default. Only terminal executions with ``finished_at`` (or
    ``started_at``) older than the cutoff are considered. Executions linked
    to retry history are skipped to avoid breaking retry hydration.
    """
    from app.models import Execution
    from app.models.monitoring_telemetry import ExecutionRetryHistory

    days = max(1, int(older_than_days))
    cutoff = datetime.now(UTC) - timedelta(days=days)
    terminal_excluded = (
        "queued",
        "running",
        "cancelling",
        "waiting_approval",
        "waiting_auth",
        "retrying",
    )
    stmt = (
        select(Execution.id)
        .where(
            Execution.status.notin_(terminal_excluded),
            func.coalesce(Execution.finished_at, Execution.started_at) < cutoff,
        )
        .order_by(Execution.id.asc())
    )
    if limit is not None and limit > 0:
        stmt = stmt.limit(int(limit))
    candidate_ids = [str(exec_id) for exec_id in db.scalars(stmt).all()]
    ids = candidate_ids
    protected: set[str] = set()
    if ids:
        retry_rows = db.execute(
            select(
                ExecutionRetryHistory.original_execution_id,
                ExecutionRetryHistory.retry_execution_id,
            ).where(
                or_(
                    ExecutionRetryHistory.original_execution_id.in_(ids),
                    ExecutionRetryHistory.retry_execution_id.in_(ids),
                )
            )
        ).all()
        for original_id, retry_id in retry_rows:
            if original_id:
                protected.add(str(original_id))
            if retry_id:
                protected.add(str(retry_id))

    store = get_object_store()
    scanned = 0
    pruned_executions = 0
    pruned_keys = 0
    pruned_bytes = 0
    skipped_protected = 0
    for execution_id in candidate_ids:
        scanned += 1
        if execution_id in protected:
            skipped_protected += 1
            continue
        keys = store.list_keys(node_output_storage_prefix(execution_id))
        if not keys:
            continue
        size = sum((store.size(key) or 0) for key in keys)
        pruned_executions += 1
        pruned_keys += len(keys)
        pruned_bytes += size
        if not apply:
            continue
        for key in keys:
            try:
                store.delete(key)
            except Exception:
                logger.warning("failed to delete payload object %s", key, exc_info=True)
        raw_results = db.scalar(
            select(Execution.results).where(Execution.id == execution_id)
        )
        results = raw_results if isinstance(raw_results, dict) else None
        if results is None:
            updated = {"_payload_pruned": True}
        elif results.get("_payload_pruned"):
            updated = results
        else:
            updated = dict(results)
            updated["_payload_pruned"] = True
            for section in ("outputs", "inputs"):
                values = updated.get(section)
                if isinstance(values, dict):
                    section_copy = dict(values)
                    for node_id, value in section_copy.items():
                        if isinstance(value, dict) and value.get("_spilled_to_object_store"):
                            section_copy[node_id] = {"_payload_pruned": True}
                    updated[section] = section_copy
        db.execute(
            update(Execution)
            .where(Execution.id == execution_id)
            .values(results=updated)
        )
    if apply and pruned_executions:
        db.commit()
    return {
        "cutoff": cutoff.isoformat(),
        "older_than_days": days,
        "apply": apply,
        "scanned": scanned,
        "skipped_protected": skipped_protected,
        "pruned_executions": pruned_executions,
        "pruned_keys": pruned_keys,
        "pruned_bytes": pruned_bytes,
    }


def gc_unreferenced_chunks(*, apply: bool = False) -> dict[str, Any]:
    """Find chunk files no remaining manifest references and optionally delete."""
    store = get_object_store()
    chunk_keys = store.list_keys(CHUNK_PREFIX)
    if not chunk_keys:
        return {"apply": apply, "chunks": 0, "unreferenced": 0, "unreferenced_bytes": 0}
    referenced: set[str] = set()
    for key in store.list_keys("execution_node_outputs/"):
        if not key.endswith(_MANIFEST_SUFFIX):
            continue
        try:
            manifest = json.loads(store.get(key).decode("utf-8"))
        except Exception:
            continue
        for entry in manifest.get("paths") or []:
            if not isinstance(entry, dict):
                continue
            for chunk in entry.get("chunks") or []:
                if isinstance(chunk, dict) and chunk.get("key"):
                    referenced.add(str(chunk["key"]))
    unreferenced = [key for key in chunk_keys if key not in referenced]
    bytes_total = sum((store.size(key) or 0) for key in unreferenced)
    if apply:
        for key in unreferenced:
            try:
                store.delete(key)
            except Exception:
                logger.warning("failed to delete unreferenced chunk %s", key, exc_info=True)
    return {
        "apply": apply,
        "chunks": len(chunk_keys),
        "referenced": len(referenced),
        "unreferenced": len(unreferenced),
        "unreferenced_bytes": bytes_total,
    }
