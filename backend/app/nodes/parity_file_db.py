"""Native PDF reader and workflow-scoped execution data nodes.

Phase 36 workstream 15 fills the last two catalog-only local candidates that
can be implemented genuinely natively:

    read_p_d_f       extract text from a PDF supplied as Base64 or binary data
    execution_data   persist small JSON values in the workflow record itself

Both nodes are local.  The PDF reader uses ``pypdf`` in memory and never fetches
a URL or touches the filesystem.  The execution-data node stores values under
``workflow.data["static_data"]`` through the normal SQLAlchemy session factory,
so values survive every execution of the same workflow (they are deliberately
*not* kept in ``ctx.storage``, which is per-run).

Registration is opt-in so importing this module never mutates the global
registry by accident::

    from app.nodes.parity_file_db import register_parity_file_db_nodes
    register_parity_file_db_nodes()
"""

from __future__ import annotations

import asyncio
import base64
import io
import json
import re
from typing import Any, Callable, Literal, NoReturn

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.engine.errors import NodeExecutionError
from app.engine.node_base import BaseNode, NodeContext, NodeResult

_MISSING = object()
_MAX_PDF_BYTES = 50 * 1024 * 1024
_MAX_STATIC_DATA_KEY = 128
_STATIC_KEY_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
_PAGE_SPEC_RE = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?$")


def _fail(node_id: str, code: str, message: str) -> NoReturn:
    raise NodeExecutionError(message, code=code, node_id=node_id, retryable=False)


def _lookup(value: Any, path: str) -> Any:
    """Resolve a dot path, returning ``_MISSING`` when it does not exist."""
    if not path:
        return value
    current: Any = value
    for part in path.split("."):
        if isinstance(current, dict) and part in current:
            current = current[part]
        else:
            return _MISSING
    return current


def _b64decode(value: str, node_id: str, label: str) -> bytes:
    """Decode standard Base64, tolerating whitespace and data: URIs."""
    cleaned = str(value).strip()
    if cleaned.startswith("data:") and "," in cleaned:
        cleaned = cleaned.split(",", 1)[1]
    cleaned = re.sub(r"\s+", "", cleaned)
    if not cleaned:
        return b""
    try:
        return base64.b64decode(cleaned, validate=True)
    except Exception as exc:
        _fail(node_id, "PDF_BASE64_INVALID", f"{label} is not valid Base64: {exc}")


def _binary_entry(item: dict[str, Any], property_name: str) -> Any:
    binary = item.get("binary")
    if not isinstance(binary, dict):
        return _MISSING
    if property_name in binary:
        return binary[property_name]
    return _lookup(binary, property_name)


def _bytes_from_binary_entry(
    entry: Any,
    node_id: str,
    ctx: NodeContext | None = None,
) -> bytes:
    """Read bytes from inline binary metadata or the shared object store."""
    if isinstance(entry, bytes):
        return entry
    if isinstance(entry, str):
        return _b64decode(entry, node_id, "Binary property")
    if not isinstance(entry, dict):
        _fail(
            node_id,
            "PDF_BINARY_INVALID",
            "Binary property must be an object or Base64 string.",
        )
    inline = entry.get("data")
    if isinstance(inline, str) and inline:
        return _b64decode(inline, node_id, "Binary data")
    if entry.get("objectKey") or entry.get("id"):
        try:
            from app.engine.binary_data import get_binary_data_buffer

            return get_binary_data_buffer(
                entry,
                user_id=getattr(ctx, "user_id", None),
                workspace_id=getattr(ctx, "workspace_id", None),
            )
        except Exception as exc:  # pragma: no cover - depends on the object store
            _fail(
                node_id,
                "PDF_BINARY_UNAVAILABLE",
                f"Binary PDF data could not be read: {exc}",
            )
    _fail(node_id, "PDF_INPUT_EMPTY", "Binary property contains no PDF data.")


def _value_as_pdf_bytes(value: Any, node_id: str, ctx: NodeContext | None) -> bytes:
    """Coerce a JSON field into PDF bytes (binary object, Base64, or raw PDF)."""
    if isinstance(value, bytes):
        return value
    if isinstance(value, dict):
        return _bytes_from_binary_entry(value, node_id, ctx)
    if not isinstance(value, str):
        _fail(
            node_id,
            "PDF_INPUT_INVALID",
            f"PDF input must be Base64 text or binary metadata, got {type(value).__name__}.",
        )
    if not value.strip():
        return b""
    # A raw PDF stored as text is rare but unambiguous; prefer it over decoding.
    if value.lstrip().startswith("%PDF-") or value.lstrip().startswith("%pdf-"):
        return value.encode("utf-8", errors="surrogateescape")
    return _b64decode(value, node_id, "PDF field")


def _extract_pdf_bytes(
    params: ReadPDFParams,
    input_items: list[dict[str, Any]],
    ctx: NodeContext | None,
) -> bytes:
    node_id = "read_p_d_f"
    if params.base64_content.strip():
        return _b64decode(params.base64_content, node_id, "base64_content")

    first = input_items[0] if input_items and isinstance(input_items[0], dict) else None
    if first is None:
        _fail(
            node_id,
            "PDF_INPUT_EMPTY",
            "No PDF supplied. Provide base64_content or an input item with binary/data content.",
        )

    entry = _binary_entry(first, params.binary_property)
    if entry is not _MISSING:
        return _bytes_from_binary_entry(entry, node_id, ctx)

    if params.source_field:
        value = _lookup(first, params.source_field)
        if value is _MISSING or value is None:
            _fail(
                node_id,
                "PDF_INPUT_MISSING",
                f"Input item has no field {params.source_field!r}.",
            )
        return _value_as_pdf_bytes(value, node_id, ctx)

    for field in ("base64", "data", "pdf", "content", "text"):
        if field not in first:
            continue
        value = first[field]
        if value is None:
            continue
        raw = _value_as_pdf_bytes(value, node_id, ctx)
        if raw:
            return raw
        _fail(node_id, "PDF_INPUT_EMPTY", f"Input field {field!r} is empty.")

    _fail(
        node_id,
        "PDF_INPUT_EMPTY",
        "No Base64 PDF content or stored binary/data field was found on the input item.",
    )


# ---------------------------------------------------------------------------
# Read PDF
# ---------------------------------------------------------------------------


class ReadPDFParams(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    base64_content: str = Field(
        default="",
        description="Base64-encoded PDF content (empty = first input item).",
    )
    binary_property: str = Field(
        default="data",
        min_length=1,
        description="Binary property name on the first input item.",
    )
    source_field: str = Field(
        default="",
        description="Optional dot path to a Base64 or binary PDF field on the first item.",
    )
    pages: str = Field(
        default="all",
        description="Page range: 'all', '2', '1-3', or '1,3,5'. Pages are 1-based.",
    )
    password: str = Field(default="", description="Password for encrypted PDFs.")
    max_size_bytes: int = Field(
        default=_MAX_PDF_BYTES,
        ge=0,
        description="Maximum accepted PDF size in bytes (0 = unlimited).",
    )

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        aliases = {
            "base64Content": "base64_content",
            "binaryPropertyName": "binary_property",
            "sourceField": "source_field",
            "pageRange": "pages",
            "maxSizeBytes": "max_size_bytes",
        }
        for source, target in aliases.items():
            if target not in value and source in value:
                value[target] = value[source]
        return value


def _load_pdf_reader(raw: bytes, password: str):
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - depends on deployment
        _fail(
            "read_p_d_f",
            "PDF_LIBRARY_MISSING",
            "PDF reading requires the pypdf package (pip install pypdf).",
        )
        raise AssertionError("unreachable") from exc

    try:
        reader = PdfReader(io.BytesIO(raw))
    except Exception as exc:
        _fail("read_p_d_f", "PDF_INVALID", f"Invalid PDF content: {exc}")

    try:
        if reader.is_encrypted:
            if not password:
                _fail(
                    "read_p_d_f",
                    "PDF_ENCRYPTED",
                    "The PDF is password-protected; supply the password parameter.",
                )
            try:
                unlocked = bool(reader.decrypt(password))
            except Exception as exc:
                _fail(
                    "read_p_d_f",
                    "PDF_PASSWORD_INVALID",
                    f"Could not decrypt the PDF with the supplied password: {exc}",
                )
            if not unlocked:
                _fail(
                    "read_p_d_f",
                    "PDF_PASSWORD_INVALID",
                    "The supplied password did not unlock the PDF.",
                )
    except NodeExecutionError:
        raise
    except Exception as exc:
        _fail("read_p_d_f", "PDF_INVALID", f"Could not open the PDF: {exc}")
    return reader


def _parse_page_range(spec: str, page_count: int) -> list[int]:
    cleaned = (spec or "").strip().lower()
    if not cleaned or cleaned == "all":
        return list(range(1, page_count + 1))

    selected: list[int] = []
    seen: set[int] = set()
    for part in cleaned.split(","):
        token = part.strip()
        match = _PAGE_SPEC_RE.fullmatch(token)
        if match is None:
            _fail(
                "read_p_d_f",
                "PDF_PAGE_RANGE",
                f"Invalid page range {spec!r}. Use 'all', '2', '1-3', or '1,3,5'.",
            )
        start = int(match.group(1))
        end = int(match.group(2) or start)
        if start < 1 or end < start or end > page_count:
            _fail(
                "read_p_d_f",
                "PDF_PAGE_RANGE",
                f"Page range {token!r} is outside the document's {page_count} page(s).",
            )
        for number in range(start, end + 1):
            if number not in seen:
                seen.add(number)
                selected.append(number)
    if not selected:
        _fail("read_p_d_f", "PDF_PAGE_RANGE", "No pages were selected.")
    return selected


def _document_metadata(reader: Any) -> dict[str, str]:
    try:
        metadata = reader.metadata
    except Exception:
        return {}
    if not metadata:
        return {}
    output: dict[str, str] = {}
    try:
        for key, value in metadata.items():
            clean_key = str(key).lstrip("/") or str(key)
            output[clean_key] = str(value)
    except Exception:
        return {}
    return output


class ReadPDFNode(BaseNode[ReadPDFParams]):
    node_type = "read_p_d_f"
    display_name = "Read PDF"
    version = 1
    description = "Extract text and page metadata from a Base64 or binary PDF."
    category = "Transform"
    icon = "read_p_d_f"
    parameters_schema = ReadPDFParams
    credential_types = []

    async def run(
        self,
        ctx: NodeContext,
        params: ReadPDFParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        raw = _extract_pdf_bytes(params, input_items or [], ctx)
        if not raw:
            _fail(
                self.node_type,
                "PDF_INPUT_EMPTY",
                "The supplied PDF content is empty.",
            )
        if params.max_size_bytes > 0 and len(raw) > params.max_size_bytes:
            _fail(
                self.node_type,
                "PDF_TOO_LARGE",
                f"PDF is {len(raw)} bytes; the limit is {params.max_size_bytes} bytes.",
            )
        if b"%PDF-" not in raw[:1024]:
            _fail(
                self.node_type,
                "PDF_INVALID",
                "The supplied data is not a PDF (missing %PDF- header).",
            )

        reader = _load_pdf_reader(raw, params.password)
        try:
            try:
                page_count = len(reader.pages)
            except Exception as exc:
                _fail(
                    self.node_type,
                    "PDF_INVALID",
                    f"Could not read the PDF page tree: {exc}",
                )
            if page_count == 0:
                _fail(self.node_type, "PDF_INVALID", "The PDF contains no pages.")
            selected = _parse_page_range(params.pages, page_count)

            pages: list[dict[str, Any]] = []
            page_metadata: list[dict[str, Any]] = []
            texts: list[str] = []
            for number in selected:
                try:
                    text = reader.pages[number - 1].extract_text() or ""
                except Exception as exc:
                    _fail(
                        self.node_type,
                        "PDF_EXTRACT_FAILED",
                        f"Could not extract text from page {number}: {exc}",
                    )
                text = str(text)
                pages.append({
                    "page_number": number,
                    "text": text,
                    "char_count": len(text),
                })
                page_metadata.append({
                    "page_number": number,
                    "char_count": len(text),
                })
                texts.append(text)
            document_metadata = _document_metadata(reader)
        finally:
            close = getattr(reader, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:
                    pass

        combined = "\n\n".join(texts)
        first = input_items[0] if input_items and isinstance(input_items[0], dict) else {}
        file_name = str(first.get("fileName") or first.get("file_name") or "")
        if not file_name:
            binary = first.get("binary") if isinstance(first.get("binary"), dict) else {}
            entry = binary.get(params.binary_property) if isinstance(binary, dict) else None
            if isinstance(entry, dict):
                file_name = str(entry.get("fileName") or "")

        return NodeResult(
            output_items=[{
                "success": True,
                "format": "pdf",
                "text": combined,
                "page_count": page_count,
                "page_numbers": selected,
                "pages": pages,
                "page_metadata": page_metadata,
                "document_metadata": document_metadata,
                "text_found": bool(combined.strip()),
                "fileName": file_name,
                "size_bytes": len(raw),
            }],
            metadata={
                "page_count": page_count,
                "selected_pages": len(selected),
                "size_bytes": len(raw),
            },
        )


# ---------------------------------------------------------------------------
# Execution Data
# ---------------------------------------------------------------------------

#: Optional session factory injection point for tests or alternate deployments.
#: ``None`` means "use app.db.get_session() at call time", which honours the
#: test harness's init_db() swap and never caches a stale engine.
_SESSION_FACTORY: Callable[[], Any] | None = None


def set_execution_data_session_factory(factory: Callable[[], Any] | None) -> None:
    """Install (or clear) the SQLAlchemy session factory used for persistence.

    Production leaves this unset.  Tests that do not run a PostgreSQL instance
    inject a SQLite-backed factory so the node still exercises real DB
    persistence instead of an in-memory fake.
    """
    global _SESSION_FACTORY
    _SESSION_FACTORY = factory


def _new_session():
    factory = _SESSION_FACTORY
    if factory is not None:
        return factory()
    from app.db import get_session

    return get_session()


def _validate_static_key(key: Any) -> str:
    if not isinstance(key, str):
        _fail(
            "execution_data",
            "EXECUTION_DATA_INVALID_KEY",
            "Execution data key must be a string.",
        )
    cleaned = key.strip()
    if not cleaned:
        _fail(
            "execution_data",
            "EXECUTION_DATA_INVALID_KEY",
            "Execution data key must not be empty.",
        )
    if len(cleaned) > _MAX_STATIC_DATA_KEY:
        _fail(
            "execution_data",
            "EXECUTION_DATA_INVALID_KEY",
            f"Execution data key must be at most {_MAX_STATIC_DATA_KEY} characters.",
        )
    if _STATIC_KEY_RE.fullmatch(cleaned) is None:
        _fail(
            "execution_data",
            "EXECUTION_DATA_INVALID_KEY",
            "Execution data key may contain only letters, digits, '_', '-', and '.' "
            "and must start with a letter, digit, or underscore.",
        )
    return cleaned


def _json_value(value: Any) -> Any:
    """Validate and normalise a value as strict JSON (NaN/Infinity rejected)."""
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError) as exc:
        _fail(
            "execution_data",
            "EXECUTION_DATA_NOT_SERIALIZABLE",
            f"Execution data value is not valid JSON: {exc}",
        )


class ExecutionDataParams(BaseModel):
    model_config = ConfigDict(populate_by_name=True, extra="allow")

    operation: Literal["set", "get", "delete"] = Field(
        default="get", description="set, get, or delete a workflow-scoped value."
    )
    key: str = Field(default="", description="Static data key (letters, digits, _ . -).")
    value: Any = Field(default=None, description="JSON value to store (set operation).")

    @model_validator(mode="before")
    @classmethod
    def _normalize(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        value = dict(data)
        operation = str(value.get("operation", "get")).strip().lower()
        aliases = {
            "save": "set",
            "store": "set",
            "write": "set",
            "load": "get",
            "read": "get",
            "remove": "delete",
            "clear": "delete",
            "unset": "delete",
        }
        value["operation"] = aliases.get(operation, operation)
        if "key" not in value and "dataKey" in value:
            value["key"] = value["dataKey"]
        return value


class ExecutionDataNode(BaseNode[ExecutionDataParams]):
    node_type = "execution_data"
    display_name = "Execution Data"
    version = 1
    description = "Store, read, or delete JSON values scoped to the current workflow."
    category = "Data"
    icon = "execution_data"
    parameters_schema = ExecutionDataParams
    idempotency = "conditionally_idempotent"

    operations: dict[str, dict[str, Any]] = {
        "set": {
            "display_name": "Set",
            "description": "Persist a JSON value under a key for this workflow.",
            "properties": ["key", "value"],
            "required": ["key"],
            "idempotency": "conditionally_idempotent",
            "retryable": False,
        },
        "get": {
            "display_name": "Get",
            "description": "Read a previously stored value, or a not-found result.",
            "properties": ["key"],
            "required": ["key"],
            "idempotency": "idempotent",
            "retryable": True,
        },
        "delete": {
            "display_name": "Delete",
            "description": "Remove a stored value; deleting a missing key is a no-op.",
            "properties": ["key"],
            "required": ["key"],
            "idempotency": "conditionally_idempotent",
            "retryable": False,
        },
    }

    async def run(
        self,
        ctx: NodeContext,
        params: ExecutionDataParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        key = _validate_static_key(params.key)
        workflow_id = getattr(ctx, "workflow_id", None)
        if not workflow_id:
            _fail(
                self.node_type,
                "EXECUTION_DATA_NO_WORKFLOW",
                "execution_data requires a workflow-scoped execution context.",
            )

        value = _json_value(params.value) if params.operation == "set" else None
        result = await asyncio.to_thread(
            self._run_sync,
            params.operation,
            str(workflow_id),
            key,
            value,
        )
        return NodeResult(output_items=[result], metadata={"operation": params.operation})

    def _run_sync(
        self,
        operation: str,
        workflow_id: str,
        key: str,
        value: Any,
    ) -> dict[str, Any]:
        try:
            from sqlalchemy import select
            from sqlalchemy.orm.attributes import flag_modified

            from app.models.workflow import WorkflowRecord
        except Exception as exc:  # pragma: no cover - import-time deployment gap
            _fail(
                self.node_type,
                "EXECUTION_DATA_DB_UNAVAILABLE",
                f"Workflow persistence is unavailable: {exc}",
            )
            raise AssertionError("unreachable") from exc

        try:
            db = _new_session()
        except Exception as exc:  # pragma: no cover - depends on deployment
            _fail(
                self.node_type,
                "EXECUTION_DATA_DB_UNAVAILABLE",
                "Could not open a database session for execution data.",
            )
            raise AssertionError("unreachable") from exc

        try:
            if operation == "get":
                record = db.get(WorkflowRecord, workflow_id)
            else:
                # Serialise concurrent set/delete calls for the same workflow.
                record = db.scalar(
                    select(WorkflowRecord)
                    .where(WorkflowRecord.id == workflow_id)
                    .with_for_update()
                )
            if record is None:
                _fail(
                    self.node_type,
                    "EXECUTION_DATA_WORKFLOW_NOT_FOUND",
                    f"Workflow {workflow_id!r} no longer exists.",
                )

            data = dict(record.data) if isinstance(record.data, dict) else {}
            raw_static = data.get("static_data")
            static = dict(raw_static) if isinstance(raw_static, dict) else {}

            if operation == "get":
                found = key in static
                return {
                    "success": True,
                    "operation": "get",
                    "key": key,
                    "workflow_id": workflow_id,
                    "found": found,
                    "value": static[key] if found else None,
                }

            if operation == "delete":
                found = key in static
                if not found:
                    return {
                        "success": True,
                        "operation": "delete",
                        "key": key,
                        "workflow_id": workflow_id,
                        "found": False,
                        "deleted": False,
                    }
                static.pop(key, None)
                result = {
                    "success": True,
                    "operation": "delete",
                    "key": key,
                    "workflow_id": workflow_id,
                    "found": True,
                    "deleted": True,
                }
            else:
                static[key] = value
                result = {
                    "success": True,
                    "operation": "set",
                    "key": key,
                    "workflow_id": workflow_id,
                    "found": True,
                    "stored": True,
                    "value": value,
                }

            data["static_data"] = static
            record.data = data
            flag_modified(record, "data")
            db.commit()
            return result
        except NodeExecutionError:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            _fail(
                self.node_type,
                "EXECUTION_DATA_PERSIST_FAILED",
                f"Execution data could not be persisted: {exc}",
            )
            raise AssertionError("unreachable") from exc
        finally:
            db.close()


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


PARITY_FILE_DB_NODES: list[type[BaseNode]] = [
    ReadPDFNode,
    ExecutionDataNode,
]


def register_parity_file_db_nodes() -> list[type[BaseNode]]:
    """Add the PDF and execution-data nodes to the global registry.

    Importing this module does not mutate the registry; the orchestrator calls
    this once during startup.  Registration goes through the same ``register``
    helper as built-in nodes, and repeated calls are safe.
    """
    from app.nodes.registry import register

    for node_class in PARITY_FILE_DB_NODES:
        register(node_class)
    return list(PARITY_FILE_DB_NODES)
