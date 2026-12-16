"""Secret redaction for execution payloads (Phase 13: workflow debugger).

The debugger surfaces raw node inputs/outputs. Nodes never see
credentials (those arrive via a side channel and are not recorded), but
node *outputs* can legitimately contain sensitive-looking material —
response headers with cookies, upstream API tokens echoed in a body,
env-derived values interpolated into parameters that then flow through
`set_data`.

Defence in depth: before an execution's trace/results leave the API,
every value stored under a key that LOOKS sensitive is replaced with a
fixed mask. Only key names are judged — ordinary fields (email, name,
total) are untouched, so debugging stays useful.

Pure functions; unit-tested directly.
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any

MASK = "••••••••"

# Substring markers (case-insensitive) that mark a KEY as sensitive.
# Mirrors SafeHTTPClient's header-redaction vocabulary.
SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "authorization",
    "auth",
    "cookie",
    "credential",
    "private_key",
    "access_key",
    "session",
    "signature",
)

_MAX_DEPTH = 12
MAX_PREVIEW_ITEMS = 10
MAX_PREVIEW_STR_LEN = 4000


def preview_sanitize(
    val: Any,
    max_items: int = MAX_PREVIEW_ITEMS,
    max_str_len: int = MAX_PREVIEW_STR_LEN,
    depth: int = 0,
) -> Any:
    """Window large lists and long strings for fast interactive API rendering.

    When an execution processes thousands of records, serializing and parsing
    megabytes of raw data freezes both the server and client UI. This truncates
    lists to the first `max_items` entries and appends an informational item with
    the true total item count and an export note.
    """

    def _sanitize(item: Any, level: int) -> Any:
        if level > 12:
            return item
        if isinstance(item, dict):
            out: dict[str, Any] = {}
            for key, child in item.items():
                if isinstance(child, (dict, list)):
                    out[key] = _sanitize(child, level + 1)
                elif isinstance(child, str) and len(child) > max_str_len:
                    out[key] = child[:max_str_len] + f"... [truncated {len(child):,} chars]"
                else:
                    out[key] = child
            return out
        if isinstance(item, list):
            # Already windowed by this function (e.g. a stored results preview);
            # do not replace the real total with the preview length.
            if (
                item
                and isinstance(item[-1], dict)
                and item[-1].get("_truncated") is True
                and "_total_count" in item[-1]
                and len(item) - 1 <= max_items
            ):
                return item
            count = len(item)
            if count > max_items:
                out_list = [_sanitize(x, level + 1) for x in item[:max_items]]
                out_list.append({
                    "_truncated": True,
                    "_total_count": count,
                    "_omitted": count - max_items,
                    "_note": f"... and {count - max_items:,} more items ({count:,} total). Use Export to download complete dataset.",
                })
                return out_list
            out_list = []
            for child in item:
                if isinstance(child, (dict, list)):
                    out_list.append(_sanitize(child, level + 1))
                elif isinstance(child, str) and len(child) > max_str_len:
                    out_list.append(child[:max_str_len] + f"... [truncated {len(child):,} chars]")
                else:
                    out_list.append(child)
            return out_list
        if isinstance(item, str) and len(item) > max_str_len:
            return item[:max_str_len] + f"... [truncated {len(item):,} chars]"
        return item

    return _sanitize(val, depth)


def preview_head_tail(
    value: Any,
    *,
    head: int = 5,
    tail: int = 3,
    max_str_len: int = 1000,
    depth: int = 0,
) -> Any:
    """Preview a large list as first N + marker + last N items.

    Unlike :func:`preview_sanitize`, the marker sits between the head and
    tail so the UI can show the beginning and end of a large result set
    without pretending the omitted middle does not exist.
    """

    def _preview(item: Any, level: int) -> Any:
        if level > 12:
            return item
        if isinstance(item, list):
            count = len(item)
            if count > head + tail:
                out_list = [_preview(x, level + 1) for x in item[:head]]
                omitted = count - head - tail
                out_list.append({
                    "_truncated": True,
                    "_total_count": count,
                    "_omitted": omitted,
                    "_note": f"... {omitted:,} more items ({count:,} total).",
                })
                out_list.extend(_preview(x, level + 1) for x in item[-tail:])
                return out_list
            return [_preview(x, level + 1) for x in item]
        if isinstance(item, dict):
            out: dict[str, Any] = {}
            for key, child in item.items():
                if isinstance(child, (dict, list)):
                    out[key] = _preview(child, level + 1)
                elif isinstance(child, str) and len(child) > max_str_len:
                    out[key] = child[:max_str_len] + f"... [truncated {len(child):,} chars]"
                else:
                    out[key] = child
            return out
        if isinstance(item, str) and len(item) > max_str_len:
            return item[:max_str_len] + f"... [truncated {len(item):,} chars]"
        return item

    return _preview(value, depth)


def preview_with_budget(
    value: Any,
    *,
    max_bytes: int = 400_000,
    max_items: int = 5000,
    max_str_len: int = 1000,
) -> Any:
    """Redact and preview a payload while keeping common results complete.

    A 972-record Salesforce query is only a few hundred KB; returning the
    whole list lets the JSON tree paginate it client-side. Once the redacted
    payload exceeds the budget (large loop item payloads, huge request
    bodies), fall back to a first-5/last-3 preview with an explicit marker.
    """
    # Oversized payloads collapse to head/tail before per-key redaction: the
    # windowing pass only touches a handful of items, avoiding a full
    # redaction copy plus JSON encode of a multi-MB body just to discard it.
    try:
        raw_size = len(json.dumps(value, default=str))
    except Exception:
        raw_size = max_bytes + 1
    if raw_size > max_bytes:
        return redact_sensitive(
            preview_head_tail(value, max_str_len=max_str_len)
        )
    redacted = redact_sensitive(value)
    try:
        encoded = json.dumps(redacted, default=str)
    except Exception:
        encoded = None
    if encoded is not None and len(encoded) <= max_bytes:
        return preview_sanitize(redacted, max_items=max_items, max_str_len=max_str_len)
    return redact_sensitive(
        preview_head_tail(value, max_str_len=max_str_len)
    )


@lru_cache(maxsize=8192)
def _is_sensitive_key(key: str) -> bool:
    lowered = key.lower()
    return any(marker in lowered for marker in SENSITIVE_KEY_MARKERS)


def redact_sensitive(value: Any, _depth: int = 0) -> Any:
    """Return a copy of *value* with sensitive-keyed strings masked."""
    if _depth > _MAX_DEPTH:
        return value
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, val in value.items():
            if isinstance(val, (dict, list)):
                out[key] = redact_sensitive(val, _depth + 1)
            elif isinstance(val, str) and _is_sensitive_key(key):
                out[key] = MASK
            else:
                out[key] = val
        return out
    if isinstance(value, list):
        return [
            redact_sensitive(v, _depth + 1) if isinstance(v, (dict, list)) else v
            for v in value
        ]
    return value


def redact_trace_steps(steps: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    """Redact the inputs/outputs/error of every trace step."""
    if not steps:
        return steps or []
    out: list[dict[str, Any]] = []
    for step in steps:
        if not isinstance(step, dict):
            continue
        scrubbed = dict(step)
        for field in ("inputs", "outputs", "full_inputs", "full_outputs", "error"):
            if field in scrubbed and scrubbed[field] is not None:
                scrubbed[field] = redact_sensitive(scrubbed[field])
        out.append(scrubbed)
    return out


def redact_results(results: dict[str, Any] | None) -> dict[str, Any] | None:
    """Redact the persisted results envelope ({outputs: node -> handle -> items})."""
    if not isinstance(results, dict):
        return results
    return redact_sensitive(results)


def redact_url(url: str | None) -> str:
    """Sanitize URL by masking secret query parameter values."""
    if not url:
        return ""
    try:
        from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

        parsed = urlparse(url)
        if not parsed.query:
            return url
        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        sanitized_pairs = []
        for k, v in query_pairs:
            if _is_sensitive_key(k):
                sanitized_pairs.append((k, MASK))
            else:
                sanitized_pairs.append((k, v))
        new_query = urlencode(sanitized_pairs)
        return urlunparse((
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            parsed.params,
            new_query,
            parsed.fragment,
        ))
    except Exception:
        return url


def redact_headers(headers: dict[str, Any] | None) -> dict[str, str]:
    """Sanitize request/response headers by masking sensitive values."""
    if not headers or not isinstance(headers, dict):
        return {}
    out: dict[str, str] = {}
    for k, v in headers.items():
        v_str = str(v) if v is not None else ""
        if _is_sensitive_key(k) or k.lower() in ("authorization", "cookie", "set-cookie", "proxy-authorization", "x-api-key", "x-auth-token"):
            out[k] = MASK
        else:
            out[k] = v_str
    return out


def redact_payload(payload: Any, max_size_bytes: int = 65536) -> tuple[Any, bool]:
    """Redact sensitive keys from payload and enforce size limit.

    Returns (sanitized_payload, is_truncated).
    """
    if payload is None:
        return None, False

    scrubbed = redact_sensitive(payload)
    is_truncated = False

    if isinstance(scrubbed, (dict, list)):
        import json

        try:
            raw = json.dumps(scrubbed, default=str)
            if len(raw) > max_size_bytes:
                is_truncated = True
                # Bound dictionary or list items
                if isinstance(scrubbed, dict):
                    scrubbed = {k: v for i, (k, v) in enumerate(scrubbed.items()) if i < 50}
                    scrubbed["_truncated_notice"] = f"Payload exceeded {max_size_bytes} bytes; truncated for telemetry storage."
                elif isinstance(scrubbed, list):
                    scrubbed = scrubbed[:50]
                    scrubbed.append(f"[{len(payload) - 50} more items truncated]")
        except Exception:
            pass
    elif isinstance(scrubbed, str):
        if len(scrubbed) > max_size_bytes:
            scrubbed = scrubbed[:max_size_bytes] + "… [TRUNCATED]"
            is_truncated = True

    return scrubbed, is_truncated


def sanitize_error(error: Any) -> tuple[str, str, str]:
    """Extract safe (error_type, error_code, error_summary) from an error object."""
    if not error:
        return "UNKNOWN_ERROR", "ERROR", "An unspecified error occurred."

    err_dict: dict[str, Any] = {}
    if isinstance(error, dict):
        err_dict = error
    elif hasattr(error, "to_dict"):
        err_dict = error.to_dict()
    else:
        err_str = str(error)
        return "EXECUTION_ERROR", "EXECUTION_FAILED", err_str[:255]

    code = str(err_dict.get("code") or "EXECUTION_FAILED")
    msg = str(err_dict.get("message") or err_dict.get("error") or "Execution failed.")

    # Determine error type category
    code_upper = code.upper()
    if any(k in code_upper for k in ("AUTH", "UNAUTHORIZED", "FORBIDDEN", "CREDENTIAL", "TOKEN")):
        error_type = "AUTHENTICATION_ERROR"
    elif any(k in code_upper for k in ("RATE_LIMIT", "429", "THROTTLED")):
        error_type = "RATE_LIMITED"
    elif any(k in code_upper for k in ("TIMEOUT", "DEADLINE")):
        error_type = "TIMEOUT"
    # Match "CONNECT_" rather than "CONNECT": the latter is a substring of
    # CONNECTOR_*, which made every connector failure (including a Salesforce
    # 400) show up as a NETWORK_ERROR in the execution diagnostic banner.
    elif any(k in code_upper for k in ("NETWORK", "CONNECT_", "CONNECTION", "DISCONNECT", "SSRF")):
        error_type = "NETWORK_ERROR"
    elif any(k in code_upper for k in ("VALIDATION", "BAD_REQUEST", "INVALID", "SCHEMA")):
        error_type = "VALIDATION_ERROR"
    elif any(k in code_upper for k in ("CONNECTOR", "PROVIDER")):
        error_type = "CONNECTOR_ERROR"
    elif any(k in code_upper for k in ("CANCEL",)):
        error_type = "CANCELLED"
    else:
        error_type = "INTERNAL_ERROR"

    # Redact any accidental tokens from message
    for marker in SENSITIVE_KEY_MARKERS:
        if f"{marker}=" in msg.lower() or f"{marker}:" in msg.lower():
            import re
            msg = re.sub(rf"(?i)({marker}[:=\s]+)[^\s,;]+", rf"\1{MASK}", msg)

    summary = msg[:255]
    return error_type, code, summary


def sanitize_csv_cell(value: Any) -> str:
    """Escape CSV formula injection triggers (=, +, -, @, \\t, \\r).

    Prepends a single quote if the cell begins with an active formula character.
    """
    if value is None:
        return ""
    val_str = str(value)
    if not val_str:
        return ""
    if val_str[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{val_str}"
    return val_str

