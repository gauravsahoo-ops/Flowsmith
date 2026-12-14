"""External secret references for credential fields.

Credential values may reference a deployment-managed secret instead of storing
the secret in Flowsmith:

    ${secret:ENV_NAME}            environment variable first, then mounted file
    ${secret:env/ENV_NAME}        environment variable only
    ${secret:file/FILE_NAME}      file under EXTERNAL_SECRETS_DIR only

References are resolved immediately before use and are never persisted or
returned by the API. The original reference stays in the encrypted credential
record, so rotating the external value does not require editing credentials.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

_SECRET_REF_RE = re.compile(r"\$\{secret:([A-Za-z0-9][A-Za-z0-9_./-]{0,255})\}")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,255}$")


class ExternalSecretError(ValueError):
    """A referenced external secret is missing or inaccessible."""


def _read_file(name: str) -> str | None:
    from app.config import get_settings

    directory = (get_settings().external_secrets_dir or "").strip()
    if not directory:
        return None
    if not _SAFE_NAME_RE.fullmatch(name or ""):
        raise ExternalSecretError(f"Invalid external secret name '{name}'.")
    root = Path(directory).expanduser().resolve()
    candidate = (root / name).resolve()
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise ExternalSecretError("External secret path escapes the secret directory.") from exc
    if not candidate.is_file():
        return None
    if candidate.stat().st_size > 64 * 1024:
        raise ExternalSecretError(f"External secret '{name}' is too large.")
    return candidate.read_text(encoding="utf-8").strip()


def resolve_external_secret(reference: str) -> str:
    """Resolve one reference name to a non-empty secret value."""
    reference = (reference or "").strip()
    if not reference:
        raise ExternalSecretError("External secret reference is empty.")

    scope = None
    name = reference
    if "/" in reference:
        scope, name = reference.split("/", 1)
        if scope not in ("env", "file"):
            raise ExternalSecretError(
                f"Unsupported external secret provider '{scope}'. Use env/ or file/."
            )

    value: str | None = None
    if scope in (None, "env"):
        value = os.environ.get(name)
    if (value is None or value == "") and scope in (None, "file"):
        value = _read_file(name)
    if value is None or value == "":
        raise ExternalSecretError(f"External secret '{reference}' is not configured.")
    return value


def resolve_refs(value: Any) -> Any:
    """Recursively replace ${secret:...} references in a decoded credential."""
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            return resolve_external_secret(match.group(1))

        return _SECRET_REF_RE.sub(replace, value)
    if isinstance(value, list):
        return [resolve_refs(item) for item in value]
    if isinstance(value, dict):
        return {key: resolve_refs(item) for key, item in value.items()}
    return value


def has_refs(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_SECRET_REF_RE.search(value))
    if isinstance(value, list):
        return any(has_refs(item) for item in value)
    if isinstance(value, dict):
        return any(has_refs(item) for item in value.values())
    return False
