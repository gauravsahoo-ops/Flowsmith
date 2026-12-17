"""Extensible Format Registry and Handlers for Flowsmith DataLoad.

Defines a modular architecture that cleanly isolates format handling into pluggable components:
- Delimited text (CSV, TSV, custom delimiters)
- ZIP archives (single or multi-file combined, nested)
- GZIP compressed archives
- Extension points for future handlers (JSON/NDJSON, Excel, XML)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
import csv
from dataclasses import dataclass, field
import fnmatch
import gzip
import io
import os
import tarfile
from typing import Any, Generator

from app.engine.errors import NodeExecutionError
from app.services.dataload.archive import (
    SUPPORTED_TABULAR_EXTENSIONS,
    ArchiveManager,
    ExtractedFileItem,
    decode_tabular_bytes,
)


@dataclass
class DataLoadOptions:
    delimiter: str | None = None
    encoding: str = "utf-8"
    format_override: str = "auto"
    has_header: bool = True
    quotechar: str = '"'
    escapechar: str | None = None
    batch_size: int = 1000
    skip_empty_lines: bool = True
    strip_whitespace: bool = True
    null_values: list[str] = field(default_factory=lambda: ["", "null", "NULL", "None", "NA", "N/A"])
    # Archive options
    archive_inner_file: str = ""
    archive_pattern: str = "*"
    archive_process_mode: str = "single"  # "single" | "combine"
    archive_header_mode: str = "union"    # "union" | "strict" | "first"
    max_nesting_depth: int = 2
    row_limit: int = 0                    # 0 for unlimited


class FormatHandler(ABC):
    """Abstract base class for all DataLoad format handlers."""

    @abstractmethod
    def can_handle(self, filename: str, header_bytes: bytes) -> bool:
        """Determine if this handler can process the given file."""
        pass

    @abstractmethod
    def parse_stream(
        self,
        raw_bytes: bytes,
        filename: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
    ) -> Generator[list[dict[str, Any]], None, None]:
        """Stream parsed records in bounded chunks."""
        pass


class DelimitedFormatHandler(FormatHandler):
    """Handler for CSV, TSV, and custom delimited text."""

    def can_handle(self, filename: str, header_bytes: bytes) -> bool:
        lower = filename.lower()
        if lower.endswith((".csv", ".tsv", ".tab", ".txt", ".dat")):
            return True
        # Try checking if content is plain ASCII/UTF-8 text
        try:
            sample = header_bytes[:512].decode("utf-8-sig")
            return any(d in sample for d in (",", "\t", ";", "|"))
        except Exception:
            return False

    def parse_stream(
        self,
        raw_bytes: bytes,
        filename: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
    ) -> Generator[list[dict[str, Any]], None, None]:
        text = decode_tabular_bytes(raw_bytes, options.encoding)
        yield from self._stream_delimited_text(
            text=text,
            source_filename=filename,
            archive_path=filename,
            options=options,
            node_id=node_id,
        )

    @classmethod
    def _stream_delimited_text(
        cls,
        text: str,
        source_filename: str,
        archive_path: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
        starting_row_number: int | None = None,
    ) -> Generator[list[dict[str, Any]], None, None]:
        """Stream parsed rows from a text string with dialect sniffing and metadata injection."""
        stream = io.StringIO(text)
        first_line = stream.readline()
        if not first_line:
            return

        # Delimiter detection
        delimiter = options.delimiter
        if delimiter in ("\\t", "tab", "\t"):
            delimiter = "\t"
        elif not delimiter:
            lower_name = source_filename.lower()
            if lower_name.endswith((".tsv", ".tab")):
                delimiter = "\t"
            else:
                tabs = first_line.count("\t")
                commas = first_line.count(",")
                semis = first_line.count(";")
                pipes = first_line.count("|")

                if tabs > commas and tabs > 0:
                    delimiter = "\t"
                elif semis > commas and semis > 0:
                    delimiter = ";"
                elif pipes > commas and pipes > 0:
                    delimiter = "|"
                else:
                    delimiter = ","

        full_content = first_line + stream.read()
        try:
            reader = csv.reader(
                io.StringIO(full_content),
                delimiter=delimiter,
                quotechar=options.quotechar or '"',
                escapechar=options.escapechar or None,
                skipinitialspace=options.strip_whitespace,
            )
        except Exception as exc:
            raise NodeExecutionError(
                f"Delimiter parsing failed on {source_filename}: {exc}",
                code="MALFORMED_DELIMITED_FILE",
                node_id=node_id,
                retryable=False,
            ) from exc

        headers: list[str] = []
        if options.has_header:
            try:
                raw_headers = next(reader)
                headers = [h.strip() if options.strip_whitespace else h for h in raw_headers]
            except StopIteration:
                return

        chunk: list[dict[str, Any]] = []
        row_num = (
            starting_row_number
            if starting_row_number is not None
            else (1 if options.has_header else 0)
        )
        null_set = set(options.null_values)
        total_emitted = 0

        for raw_row in reader:
            row_num += 1
            if options.skip_empty_lines and not any(f.strip() for f in raw_row):
                continue

            row_dict: dict[str, Any] = {}
            if options.has_header:
                for idx, h in enumerate(headers):
                    val = raw_row[idx] if idx < len(raw_row) else None
                    if val is not None and options.strip_whitespace and isinstance(val, str):
                        val = val.strip()
                    if val in null_set:
                        val = None
                    row_dict[h] = val
            else:
                for idx, val in enumerate(raw_row):
                    if val is not None and options.strip_whitespace and isinstance(val, str):
                        val = val.strip()
                    if val in null_set:
                        val = None
                    row_dict[f"column_{idx+1}"] = val

            # Inject source tracking metadata
            row_dict["_row_number"] = row_num
            row_dict["_source_file"] = source_filename
            row_dict["_archive_path"] = archive_path

            chunk.append(row_dict)
            total_emitted += 1

            if options.row_limit > 0 and total_emitted >= options.row_limit:
                yield chunk
                return

            if len(chunk) >= options.batch_size:
                yield chunk
                chunk = []

        if chunk:
            yield chunk


def _archive_item_headers(item: ExtractedFileItem, options: DataLoadOptions) -> list[str]:
    first_line = item.text.splitlines()[:1]
    if not first_line:
        return []
    delim = options.delimiter or ("\t" if item.format == "tsv" else ",")
    if delim in ("\\t", "tab", "\t"):
        delim = "\t"
    try:
        return [
            h.strip() if options.strip_whitespace else h
            for h in next(csv.reader([first_line[0]], delimiter=delim))
        ]
    except Exception:
        return []


def _stream_combined_archive_files(
    files: list[ExtractedFileItem],
    options: DataLoadOptions,
    *,
    node_id: str = "data_load",
) -> Generator[list[dict[str, Any]], None, None]:
    """Combine multiple tabular files honoring strict/union/first header modes."""
    first_headers: list[str] | None = None
    union_headers: list[str] = []
    prepared: list[tuple[ExtractedFileItem, list[str], DataLoadOptions]] = []

    for item in files:
        current_headers = _archive_item_headers(item, options) if options.has_header else []
        if options.has_header:
            if first_headers is None:
                first_headers = current_headers
            elif options.archive_header_mode == "strict" and current_headers != first_headers:
                raise NodeExecutionError(
                    f"Header mismatch in combined archive: '{item.archive_path}' headers {current_headers} do not match initial headers {first_headers}.",
                    code="ARCHIVE_HEADER_MISMATCH",
                    node_id=node_id,
                    retryable=False,
                )
            if options.archive_header_mode == "union":
                for header in current_headers:
                    if header not in union_headers:
                        union_headers.append(header)

        opts = options
        if item.format == "tsv" and not options.delimiter:
            opts = DataLoadOptions(**{**options.__dict__, "delimiter": "\t"})
        prepared.append((item, current_headers, opts))

    if options.has_header and options.archive_header_mode == "union":
        target_headers = union_headers
    elif options.has_header:
        target_headers = list(first_headers or [])
    else:
        target_headers = []

    global_row_offset = 0
    for item, current_headers, opts in prepared:
        if not item.text.strip():
            continue
        for batch in DelimitedFormatHandler._stream_delimited_text(
            text=item.text,
            source_filename=item.filename,
            archive_path=item.archive_path,
            options=opts,
            node_id=node_id,
            starting_row_number=global_row_offset,
        ):
            if options.has_header and target_headers and current_headers and options.archive_header_mode in ("union", "first"):
                mapped_batch: list[dict[str, Any]] = []
                for row in batch:
                    mapped: dict[str, Any] = {}
                    if options.archive_header_mode == "first":
                        for idx, target_header in enumerate(target_headers):
                            if idx < len(current_headers):
                                mapped[target_header] = row.get(current_headers[idx])
                            else:
                                mapped[target_header] = row.get(target_header)
                    else:
                        for target_header in target_headers:
                            mapped[target_header] = row.get(target_header)
                    for meta_key, meta_val in row.items():
                        if meta_key.startswith("_"):
                            mapped[meta_key] = meta_val
                    mapped_batch.append(mapped)
                batch = mapped_batch
            yield batch
            global_row_offset += len(batch)


def _stream_archive_items(
    items: list[ExtractedFileItem],
    options: DataLoadOptions,
    *,
    node_id: str = "data_load",
) -> Generator[list[dict[str, Any]], None, None]:
    if options.archive_process_mode == "combine" and len(items) > 1:
        yield from _stream_combined_archive_files(items, options, node_id=node_id)
        return
    item = items[0]
    opts = options
    if item.format == "tsv" and not options.delimiter:
        opts = DataLoadOptions(**{**options.__dict__, "delimiter": "\t"})
    yield from DelimitedFormatHandler._stream_delimited_text(
        text=item.text,
        source_filename=item.filename,
        archive_path=item.archive_path,
        options=opts,
        node_id=node_id,
    )


class ZipArchiveFormatHandler(FormatHandler):
    """Handler for ZIP archives containing single or multiple CSV/TSV files."""

    def can_handle(self, filename: str, header_bytes: bytes) -> bool:
        return (
            filename.lower().endswith(".zip")
            or header_bytes.startswith(b"PK\x03\x04")
            or header_bytes.startswith(b"PK\x05\x06")
        )

    def parse_stream(
        self,
        raw_bytes: bytes,
        filename: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
    ) -> Generator[list[dict[str, Any]], None, None]:
        extracted_files, unsupported = ArchiveManager.extract_tabular_files(
            raw_bytes,
            target_entry=options.archive_inner_file,
            path_pattern=options.archive_pattern,
            process_mode=options.archive_process_mode,
            max_nesting_depth=options.max_nesting_depth,
            encoding=options.encoding,
            node_id=node_id,
        )

        if not extracted_files:
            raise NodeExecutionError(
                f"No matching tabular files found in archive '{filename}'. Unsupported entries: {unsupported}",
                code="NO_SUPPORTED_FILES",
                node_id=node_id,
                retryable=False,
            )
        yield from _stream_archive_items(extracted_files, options, node_id=node_id)


def _extract_tar_tabular_files(
    raw_bytes: bytes,
    *,
    target_entry: str = "",
    path_pattern: str = "*",
    process_mode: str = "single",
    max_nesting_depth: int = 2,
    current_depth: int = 0,
    parent_archive_path: str = "",
    encoding: str = "utf-8",
    node_id: str = "data_load",
) -> tuple[list[ExtractedFileItem], list[str]]:
    """Safely extract tabular entries from TAR / TAR.GZ bytes."""
    try:
        with tarfile.open(fileobj=io.BytesIO(raw_bytes), mode="r:") as tf:
            members = tf.getmembers()
            if len(members) > 1000:
                raise NodeExecutionError(
                    f"TAR security violation: Archive contains {len(members)} entries, exceeding safety limit of 1000.",
                    code="TAR_TOO_MANY_ENTRIES",
                    node_id=node_id,
                    retryable=False,
                )
            total_size = 0
            direct_members: list[tarfile.TarInfo] = []
            nested_members: list[tarfile.TarInfo] = []
            for member in members:
                norm = member.name.replace("\\", "/")
                if member.issym() or member.islnk():
                    raise NodeExecutionError(
                        f"TAR security violation: Link entry '{member.name}' is prohibited.",
                        code="TAR_LINK_REJECTED",
                        node_id=node_id,
                        retryable=False,
                    )
                if member.isdir():
                    continue
                if not member.isfile():
                    continue
                if (
                    "../" in norm
                    or norm.startswith("../")
                    or norm.startswith("/")
                    or (len(norm) >= 2 and norm[1] == ":")
                ):
                    raise NodeExecutionError(
                        f"TAR security violation: Path traversal detected in entry '{member.name}'.",
                        code="TAR_PATH_TRAVERSAL",
                        node_id=node_id,
                        retryable=False,
                    )
                if member.size > 100_000_000:
                    raise NodeExecutionError(
                        f"TAR security violation: Entry '{member.name}' exceeds maximum allowed size.",
                        code="TAR_ENTRY_TOO_LARGE",
                        node_id=node_id,
                        retryable=False,
                    )
                total_size += max(0, member.size)
                if total_size > 150_000_000:
                    raise NodeExecutionError(
                        "TAR security violation: Archive uncompressed total exceeds safety limit.",
                        code="TAR_TOTAL_TOO_LARGE",
                        node_id=node_id,
                        retryable=False,
                    )
                lower = norm.lower()
                if lower.endswith((".tar", ".tar.gz", ".tgz")):
                    nested_members.append(member)
                else:
                    direct_members.append(member)

            extracted: list[ExtractedFileItem] = []
            unsupported: list[str] = []

            for nested in nested_members:
                if current_depth + 1 > max_nesting_depth:
                    raise NodeExecutionError(
                        f"Archive security violation: Nested archive '{nested.name}' exceeds maximum nesting depth ({max_nesting_depth}).",
                        code="TAR_NESTING_DEPTH_EXCEEDED",
                        node_id=node_id,
                        retryable=False,
                    )
                handle = tf.extractfile(nested)
                if handle is None:
                    continue
                nested_bytes = handle.read()
                if nested.name.lower().endswith((".tar.gz", ".tgz")):
                    try:
                        nested_bytes = gzip.decompress(nested_bytes)
                    except Exception as exc:
                        raise NodeExecutionError(
                            f"Corrupted or invalid nested TAR.GZ archive '{nested.name}': {exc}",
                            code="CORRUPT_TAR",
                            node_id=node_id,
                            retryable=False,
                        ) from exc
                sub_parent = f"{parent_archive_path}/{nested.name}" if parent_archive_path else nested.name
                sub_items, sub_unsupported = _extract_tar_tabular_files(
                    nested_bytes,
                    target_entry=target_entry,
                    path_pattern=path_pattern,
                    process_mode=process_mode,
                    max_nesting_depth=max_nesting_depth,
                    current_depth=current_depth + 1,
                    parent_archive_path=sub_parent,
                    encoding=encoding,
                    node_id=node_id,
                )
                extracted.extend(sub_items)
                unsupported.extend(sub_unsupported)

            for member in direct_members:
                name = member.name
                lower = name.lower()
                if not lower.endswith(SUPPORTED_TABULAR_EXTENSIONS):
                    unsupported.append(name)
                    continue
                target = target_entry.strip().lower()
                matches_target = (
                    not target
                    or lower == target
                    or os.path.basename(lower) == target
                    or lower.endswith("/" + target)
                )
                pattern = (path_pattern or "*").strip().lower() or "*"
                matches_pattern = (
                    pattern == "*"
                    or fnmatch.fnmatch(lower, pattern)
                    or fnmatch.fnmatch(os.path.basename(lower), pattern)
                )
                if not (matches_target and matches_pattern):
                    continue
                handle = tf.extractfile(member)
                if handle is None:
                    continue
                data_bytes = handle.read()
                text = decode_tabular_bytes(data_bytes, encoding)
                is_tsv = lower.endswith((".tsv", ".tab")) or (
                    "\t" in text and text.count("\t") > text.count(",")
                )
                full_path = f"{parent_archive_path}/{name}" if parent_archive_path else name
                extracted.append(
                    ExtractedFileItem(
                        filename=os.path.basename(name),
                        archive_path=full_path,
                        text=text,
                        format="tsv" if is_tsv else "csv",
                        suggested_delimiter="\t" if is_tsv else ",",
                        nested_depth=current_depth,
                        size_bytes=len(data_bytes),
                    )
                )

            if process_mode == "single" and len(extracted) > 1:
                if target_entry:
                    exact = [item for item in extracted if item.filename.lower() == target_entry.lower()]
                    extracted = [exact[0]] if exact else [extracted[0]]
                else:
                    extracted = [extracted[0]]

            if not extracted and not nested_members:
                if target_entry:
                    raise NodeExecutionError(
                        f"Target entry '{target_entry}' was not found in archive.",
                        code="ENTRY_NOT_FOUND",
                        node_id=node_id,
                        retryable=False,
                    )
                if direct_members and not any(
                    m.name.lower().endswith(SUPPORTED_TABULAR_EXTENSIONS) for m in direct_members
                ):
                    raise NodeExecutionError(
                        f"Archive contains no supported tabular files (.csv, .tsv). Found: {[m.name for m in direct_members]}",
                        code="NO_SUPPORTED_FILES",
                        node_id=node_id,
                        retryable=False,
                    )
            return extracted, unsupported
    except NodeExecutionError:
        raise
    except (tarfile.TarError, EOFError) as exc:
        raise NodeExecutionError(
            f"Corrupted or invalid TAR archive: {exc}",
            code="CORRUPT_TAR",
            node_id=node_id,
            retryable=False,
        ) from exc


class TarArchiveFormatHandler(FormatHandler):
    """Handler for TAR / TAR.GZ archives containing CSV/TSV files."""

    def can_handle(self, filename: str, header_bytes: bytes) -> bool:
        return (
            filename.lower().endswith(".tar")
            or (len(header_bytes) >= 262 and header_bytes[257:262] == b"ustar")
        )

    def parse_stream(
        self,
        raw_bytes: bytes,
        filename: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
    ) -> Generator[list[dict[str, Any]], None, None]:
        extracted_files, unsupported = _extract_tar_tabular_files(
            raw_bytes,
            target_entry=options.archive_inner_file,
            path_pattern=options.archive_pattern,
            process_mode=options.archive_process_mode,
            max_nesting_depth=options.max_nesting_depth,
            encoding=options.encoding,
            node_id=node_id,
        )
        if not extracted_files:
            raise NodeExecutionError(
                f"No matching tabular files found in archive '{filename}'. Unsupported entries: {unsupported}",
                code="NO_SUPPORTED_FILES",
                node_id=node_id,
                retryable=False,
            )
        yield from _stream_archive_items(extracted_files, options, node_id=node_id)


class GzipFormatHandler(FormatHandler):
    """Handler for GZIP compressed files (.gz) and compressed TAR archives."""

    def can_handle(self, filename: str, header_bytes: bytes) -> bool:
        return filename.lower().endswith(".gz") or header_bytes.startswith(b"\x1f\x8b")

    def parse_stream(
        self,
        raw_bytes: bytes,
        filename: str,
        options: DataLoadOptions,
        *,
        node_id: str = "data_load",
    ) -> Generator[list[dict[str, Any]], None, None]:
        try:
            decompressed = gzip.decompress(raw_bytes)
        except Exception as exc:
            raise NodeExecutionError(
                f"Corrupted or invalid GZIP file '{filename}': {exc}",
                code="CORRUPT_GZIP",
                node_id=node_id,
                retryable=False,
            ) from exc

        lower = filename.lower()
        if lower.endswith((".tar.gz", ".tgz")) or (
            len(decompressed) >= 262 and decompressed[257:262] == b"ustar"
        ):
            inner_name = filename[:-4] + ".tar" if lower.endswith(".tgz") else (
                filename[:-3] if lower.endswith(".gz") else f"{filename}.tar"
            )
            tar_handler = TarArchiveFormatHandler()
            yield from tar_handler.parse_stream(
                decompressed, inner_name, options, node_id=node_id
            )
            return

        decompressed_name = (
            filename[:-3] if lower.endswith(".gz") else f"{filename}.decompressed"
        )
        text = decode_tabular_bytes(decompressed, options.encoding)
        yield from DelimitedFormatHandler._stream_delimited_text(
            text=text,
            source_filename=decompressed_name,
            archive_path=filename,
            options=options,
            node_id=node_id,
        )


class FormatRegistry:
    """Registry managing available file format handlers."""

    _handlers: list[FormatHandler] = [
        ZipArchiveFormatHandler(),
        TarArchiveFormatHandler(),
        GzipFormatHandler(),
        DelimitedFormatHandler(),
    ]

    SUPPORTED_FORMATS = [
        "csv",
        "tsv",
        "tar",
        "zip",
        "gzip",
    ]

    PLANNED_FORMATS = [
        "json",
        "jsonl",
        "ndjson",
        "xml",
        "xlsx",
    ]

    @classmethod
    def register_handler(cls, handler: FormatHandler, at_beginning: bool = True) -> None:
        """Register a custom format handler."""
        if at_beginning:
            cls._handlers.insert(0, handler)
        else:
            cls._handlers.append(handler)

    @classmethod
    def get_handler(cls, filename: str, header_bytes: bytes) -> FormatHandler:
        """Find the matching format handler."""
        for handler in cls._handlers:
            if handler.can_handle(filename, header_bytes):
                return handler
        raise NodeExecutionError(
            f"Unsupported file format for '{filename}'. Currently supported formats: {cls.SUPPORTED_FORMATS}",
            code="UNSUPPORTED_FORMAT",
            node_id="data_load",
            retryable=False,
        )
