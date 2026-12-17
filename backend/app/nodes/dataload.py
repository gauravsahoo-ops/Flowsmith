"""Flowsmith DataLoad Node.

Universal File Ingestion and Transformation Engine.
Supports:
- Option A: Upload File (Direct drag-and-drop, ObjectStore file_id, Base64 Data URL)
- Option B: Download from URL (SSRF-protected, safe redirects, auth, size caps)
- Delimited text (CSV, TSV, custom delimiters, quotes, null values)
- ZIP archives (single file or combined files, nested directories, nested archives)
- GZIP archives (.gz)
- Field validation, visual mapping, deduplication, and database persistence.
"""

from __future__ import annotations

import inspect
import logging
import time
import uuid
from typing import Any, Literal
from pydantic import BaseModel, Field

from app.engine.node_base import BaseNode, NodeContext, NodeResult
from app.engine.errors import NodeExecutionError
from app.engine.expressions import interpolate
from app.nodes.registry import register
from app.services.dataload.registry import DataLoadOptions
from app.services.dataload.service import DataLoadService
from app.services.dataload.ssrf_validator import redact_sensitive_url
from app.services.csv_service import CsvService
from app.db import get_session

logger = logging.getLogger(__name__)


def _rss_mb() -> float | None:
    """Best-effort process RSS for diagnosing worker OOM/restarts."""
    try:
        import importlib
        import sys

        resource = importlib.import_module("resource")
        value = float(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        return round(value / (1024 * 1024 if sys.platform == "darwin" else 1024), 1)
    except Exception:
        return None


class DataLoadParams(BaseModel):
    # Source configuration
    source_mode: Literal["upload", "url", "file_path", "inline", "auto"] = Field(
        default="auto",
        description="Source mode: 'upload' (imported/uploaded file), 'url' (download link), 'file_path', or 'inline'.",
    )
    download_url: str = Field(
        default="",
        description="Remote HTTP/HTTPS download link (supports {{ expressions }}).",
    )
    credential_id: str = Field(
        default="",
        description="Flowsmith credential ID for authenticated URL downloads.",
    )
    auth_type: Literal["none", "bearer", "basic", "custom_header"] = Field(
        default="none",
        description="Authentication type for download link: none, bearer, basic, or custom_header.",
    )
    auth_token: str = Field(
        default="",
        description="Authentication token or Basic user:pass string (supports {{ expressions }}).",
    )
    timeout_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=300.0,
        description="Maximum download timeout in seconds.",
    )
    max_download_bytes: int = Field(
        default=52_428_800,
        ge=1024,
        le=209_715_200,
        description="Maximum allowed download size in bytes (default 50 MB, max 200 MB).",
    )

    # Local / ObjectStore sources
    file_id: str = Field(
        default="",
        description="Flowsmith ObjectStore file ID.",
    )
    file_name: str = Field(
        default="",
        description="Original uploaded file name.",
    )
    file_path: str = Field(
        default="",
        description="Path to file on local filesystem or container.",
    )
    csv_content: str = Field(
        default="",
        description="Inline raw text or base64 data URL (e.g. data:application/zip;base64,...).",
    )

    # Format & Delimiter Settings
    format_override: str = Field(
        default="auto",
        description="Format override: auto, csv, tsv, zip, gz.",
    )
    delimiter: str = Field(
        default="",
        description="Field delimiter (comma ',', tab '\\t', semicolon ';', pipe '|'). Empty for auto-detect.",
    )
    encoding: str = Field(
        default="utf-8",
        description="Text encoding (default utf-8, handles UTF-8 BOM automatically).",
    )
    has_header: bool = Field(
        default=True,
        description="Whether the first row contains column headers.",
    )
    quotechar: str = Field(
        default='"',
        description="Quote character enclosing fields.",
    )
    escapechar: str = Field(
        default="",
        description="Escape character.",
    )
    null_values: list[str] = Field(
        default_factory=lambda: ["", "null", "NULL", "None", "NA", "N/A"],
        description="Strings to treat as null values.",
    )

    # Archive Settings
    archive_inner_file: str = Field(
        default="",
        description="Target filename or path inside archive to extract.",
    )
    archive_pattern: str = Field(
        default="*",
        description="Glob pattern for selecting files inside archive (e.g. *.csv or **/*.tsv).",
    )
    archive_process_mode: Literal["single", "combine"] = Field(
        default="single",
        description="Archive process mode: 'single' (first matching file) or 'combine' (combine all matching files).",
    )
    archive_header_mode: Literal["union", "strict", "first"] = Field(
        default="union",
        description="Header handling when combining archive files: union, strict, or first.",
    )
    max_nesting_depth: int = Field(
        default=2,
        ge=0,
        le=5,
        description="Maximum allowed nested archive depth.",
    )

    # Processing & Downstream options
    batch_size: int = Field(
        default=1000,
        ge=1,
        le=10000,
        description="Processing and database batch size (range: 1-10000).",
    )
    row_limit: int = Field(
        default=0,
        ge=0,
        description="Maximum rows to process (0 for unlimited).",
    )
    max_in_memory_records: int = Field(
        default=10000,
        ge=1,
        le=100000,
        description=(
            "Maximum parsed records retained in memory and emitted downstream. "
            "Rows above this limit are counted in total_parsed but not emitted."
        ),
    )
    raise_on_truncation: bool = Field(
        default=False,
        description=(
            "Raise DATALOAD_TRUNCATED when parsed rows exceed "
            "max_in_memory_records instead of returning a partial result."
        ),
    )
    raise_on_error: bool = Field(
        default=False,
        description=(
            "Raise download/parse errors instead of returning success=false, "
            "so engine-level retries can apply."
        ),
    )
    target_object: str = Field(
        default="",
        description="Optional target schema object (Contact, Lead, etc.).",
    )
    field_mapping: dict[str, str] = Field(
        default_factory=dict,
        description="Optional source column to target field mapping.",
    )
    duplicate_policy: Literal["skip", "update", "error"] = Field(
        default="skip",
        description="Duplicate handling policy: skip, update, or error.",
    )
    dedup_key: str = Field(
        default="Email",
        description="Primary key used for duplicate detection.",
    )
    persist_to_db: bool = Field(
        default=False,
        description="Persist parsed records into staged database table.",
    )
    execution_id: str = Field(
        default="",
        description="Execution correlation ID (auto-generated if empty).",
    )


@register
class DataLoadNode(BaseNode[DataLoadParams]):
    node_type = "flowsmith.data_load"
    display_name = "CSV Parser"
    version = 1
    description = "Download, import, and parse CSV, TSV, and delimited files into clean records."
    category = "Data Transformation"
    icon = "data_load"
    parameters_schema = DataLoadParams
    credential_types = ["http", "basic_auth", "bearer_auth", "header_auth", "api_key"]
    idempotency = "idempotent"

    async def run(
        self,
        ctx: NodeContext,
        params: DataLoadParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        started_at = time.perf_counter()
        execution_ref = params.execution_id or getattr(ctx, "execution_id", None) or "-"
        first_item = input_items[0] if input_items else {}

        # 1. Resolve expressions in download_url and auth_token if present
        raw_url = params.download_url
        if not raw_url and "download_url" in first_item:
            raw_url = str(first_item["download_url"])
        elif not raw_url and "url" in first_item:
            raw_url = str(first_item["url"])

        resolved_url = ""
        if raw_url:
            resolved_url = str(interpolate(raw_url, base_item=first_item))

        logger.info(
            "csv_parser start execution=%s source_mode=%s url=%s timeout=%ss max_bytes=%s rss_mb=%s",
            execution_ref,
            params.source_mode,
            redact_sensitive_url(resolved_url) if resolved_url else "",
            params.timeout_seconds,
            params.max_download_bytes,
            _rss_mb(),
        )

        # Check credentials from ctx if credential_id is set
        auth_type = params.auth_type
        auth_token = params.auth_token
        get_credential: Any = getattr(ctx, "get_credential", None)
        if params.credential_id and callable(get_credential):
            try:
                credential_result = get_credential(params.credential_id)
                cred: Any = (
                    await credential_result
                    if inspect.isawaitable(credential_result)
                    else credential_result
                )
                if cred:
                    if "token" in cred:
                        auth_type = "bearer"
                        auth_token = cred["token"]
                    elif "api_key" in cred:
                        auth_type = "bearer"
                        auth_token = cred["api_key"]
                    elif "username" in cred and "password" in cred:
                        auth_type = "basic"
                        auth_token = f"{cred['username']}:{cred['password']}"
            except Exception:
                pass

        if auth_token:
            auth_token = str(interpolate(auth_token, base_item=first_item))

        # Check if environment is dev (to allow loopback in tests)
        from app.config import get_settings
        allow_loopback = False
        try:
            allow_loopback = get_settings().app_env != "production"
        except Exception:
            pass

        # 2. Resolve payload bytes using DataLoadService
        try:
            raw_bytes, filename_hint, source_meta = await DataLoadService.resolve_payload_bytes(
                source_mode=params.source_mode,
                download_url=resolved_url,
                file_id=params.file_id or str(first_item.get("file_id", "")),
                file_name=params.file_name or str(first_item.get("file_name", first_item.get("filename", ""))),
                file_path=params.file_path or str(first_item.get("file_path", "")),
                csv_content=params.csv_content or str(first_item.get("csv", first_item.get("content", ""))),
                auth_type=auth_type,
                auth_token=auth_token,
                timeout_seconds=params.timeout_seconds,
                max_download_bytes=params.max_download_bytes,
                allow_loopback_in_dev=allow_loopback,
                node_id="flowsmith.data_load",
                user_id=getattr(ctx, "user_id", None),
                workspace_id=getattr(ctx, "workspace_id", None),
            )
        except NodeExecutionError as exc:
            logger.exception(
                "csv_parser payload resolution failed execution=%s source_mode=%s url=%s code=%s",
                execution_ref,
                params.source_mode,
                redact_sensitive_url(resolved_url) if resolved_url else "",
                getattr(exc, "code", "DATA_LOAD_ERROR"),
            )
            raise

        logger.info(
            "csv_parser downloaded execution=%s source=%s filename=%s bytes=%s content_type=%s redirects=%s elapsed_ms=%.1f rss_mb=%s",
            execution_ref,
            source_meta.get("source_type"),
            filename_hint,
            len(raw_bytes),
            source_meta.get("content_type", ""),
            source_meta.get("redirect_count", 0),
            (time.perf_counter() - started_at) * 1000,
            _rss_mb(),
        )

        # 3. Build options
        load_opts = DataLoadOptions(
            delimiter=params.delimiter or None,
            encoding=params.encoding,
            format_override=params.format_override,
            has_header=params.has_header,
            quotechar=params.quotechar or '"',
            escapechar=params.escapechar or None,
            batch_size=params.batch_size,
            null_values=params.null_values,
            archive_inner_file=params.archive_inner_file,
            archive_pattern=params.archive_pattern,
            archive_process_mode=params.archive_process_mode,
            archive_header_mode=params.archive_header_mode,
            max_nesting_depth=params.max_nesting_depth,
            row_limit=params.row_limit,
        )

        exec_id = params.execution_id or (getattr(ctx, "execution_id", None) or f"exec_{uuid.uuid4().hex[:12]}")

        # 4. Stream and parse records (Single Responsibility Principle)
        total_parsed = 0
        batch_count = 0
        accumulated_records: list[dict[str, Any]] = []
        max_records = params.max_in_memory_records
        persisted_count = 0
        persisted_duration_ms = 0.0

        logger.info(
            "csv_parser parsing execution=%s filename=%s source=%s persist_to_db=%s",
            execution_ref,
            filename_hint,
            source_meta.get("source_type"),
            params.persist_to_db,
        )

        try:
            with get_session() as db:
                for batch in DataLoadService.stream_parsed_records(
                    raw_bytes=raw_bytes,
                    filename=filename_hint,
                    options=load_opts,
                    node_id="flowsmith.data_load",
                ):
                    batch_count += 1
                    # Pure parsing: if optional field_mapping is provided, apply column mapping
                    if params.field_mapping:
                        processed_batch = []
                        for row in batch:
                            mapped_row = {params.field_mapping.get(k, k): v for k, v in row.items()}
                            processed_batch.append(mapped_row)
                        batch = processed_batch

                    total_parsed += len(batch)
                    if batch_count % 10 == 0:
                        logger.debug(
                            "csv_parser progress execution=%s batches=%s records=%s elapsed_ms=%.1f",
                            execution_ref,
                            batch_count,
                            total_parsed,
                            (time.perf_counter() - started_at) * 1000,
                        )

                    # Persist chunk to database if requested
                    if params.persist_to_db and batch:
                        try:
                            p_res = CsvService.persist_staged_records(
                                db=db,
                                execution_id=exec_id,
                                valid_records=batch,
                                batch_size=params.batch_size,
                            )
                            persisted_count += p_res.inserted_count
                            persisted_duration_ms += p_res.duration_ms
                        except Exception as exc:
                            logger.error("Failed to persist staged records chunk: %s", exc)

                    if len(accumulated_records) < max_records:
                        avail = max_records - len(accumulated_records)
                        accumulated_records.extend(batch[:avail])

        except NodeExecutionError as exc:
            logger.exception(
                "csv_parser parse failed execution=%s filename=%s source=%s batches=%s records=%s code=%s rss_mb=%s",
                execution_ref,
                filename_hint,
                source_meta.get("source_type"),
                batch_count,
                total_parsed,
                getattr(exc, "code", "DATA_LOAD_ERROR"),
                _rss_mb(),
            )
            if params.raise_on_error:
                raise
            return NodeResult(output_items=[{
                "success": False,
                "error": str(exc.message if hasattr(exc, "message") else exc),
                "error_code": getattr(exc, "code", "DATA_LOAD_ERROR"),
                "total_parsed": total_parsed,
            }])

        logger.info(
            "csv_parser completed execution=%s filename=%s source=%s batches=%s records=%s persisted=%s elapsed_ms=%.1f rss_mb=%s",
            execution_ref,
            filename_hint,
            source_meta.get("source_type"),
            batch_count,
            total_parsed,
            persisted_count,
            (time.perf_counter() - started_at) * 1000,
            _rss_mb(),
        )

        # Calculate metrics using independent separate methods (SRP)
        dedup_key = params.dedup_key if params.dedup_key else None
        unique_count = CsvService.calculate_unique_count(accumulated_records, key=dedup_key)
        duplicate_count = CsvService.calculate_duplicate_count(accumulated_records, key=dedup_key)
        duplicate_records = CsvService.find_duplicates(accumulated_records, key=dedup_key) if duplicate_count > 0 else []
        emitted_records = len(accumulated_records)
        truncated = total_parsed > emitted_records

        if truncated and params.raise_on_truncation:
            raise NodeExecutionError(
                f"Data Load truncated {total_parsed - emitted_records:,} record(s): "
                f"parsed {total_parsed:,}, emitted {emitted_records:,}, "
                f"max_in_memory_records={max_records:,}.",
                code="DATALOAD_TRUNCATED",
                node_id="flowsmith.data_load",
                retryable=False,
                details={
                    "total_parsed": total_parsed,
                    "emitted_records": emitted_records,
                    "max_in_memory_records": max_records,
                },
            )

        summary = {
            "success": True,
            "execution_id": exec_id,
            "filename": filename_hint,
            "source_type": source_meta.get("source_type", params.source_mode),
            "total_parsed": total_parsed,
            "total_records": total_parsed,
            "emitted_records": emitted_records,
            "truncated": truncated,
            "unique_count": unique_count,
            "duplicate_count": duplicate_count,
            "invalid_count": 0,
            "persisted_count": persisted_count,
            "persistence_duration_ms": round(persisted_duration_ms, 2),
            "target_object": params.target_object,
            "duplicate_policy": params.duplicate_policy,
            "streaming_mode": "constant_memory_chunked",
            "staged_table": "staged_contacts" if params.persist_to_db else None,
            "source_metadata": source_meta,
        }

        output_item = {
            "success": True,
            "summary": summary,
            "records": accumulated_records,
            "rows": accumulated_records,
            "invalid_records": [],
            "duplicate_records": duplicate_records[:50],
        }

        return NodeResult(output_items=[output_item])
