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


def _read_vault(path: str, field: str) -> str:
    from urllib.parse import urlparse

    import httpx

    from app.config import get_settings

    settings = get_settings()
    addr = (settings.vault_addr or "").strip().rstrip("/")
    token = (settings.vault_token or "").strip()
    if not addr or not token:
        raise ExternalSecretError("Vault is not configured.")
    parsed = urlparse(addr)
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ExternalSecretError("Vault address must use HTTPS unless it is localhost.")
    mount = (settings.vault_mount or "secret").strip("/")
    url = f"{addr}/v1/{mount}/data/{path.lstrip('/')}"
    headers = {"X-Vault-Token": token}
    if settings.vault_namespace:
        headers["X-Vault-Namespace"] = settings.vault_namespace
    try:
        response = httpx.get(url, headers=headers, timeout=10.0)
    except Exception as exc:
        raise ExternalSecretError("Could not reach Vault.") from exc
    if response.status_code == 404:
        raise ExternalSecretError(f"External secret 'vault/{path}' is not configured.")
    if response.status_code >= 400:
        raise ExternalSecretError(f"Vault returned HTTP {response.status_code}.")
    try:
        data = response.json()["data"]["data"]
    except (KeyError, TypeError, ValueError) as exc:
        raise ExternalSecretError("Vault response did not contain KV v2 data.") from exc
    current: Any = data
    for part in field.split("."):
        if not isinstance(current, dict) or part not in current:
            raise ExternalSecretError(f"Vault field '{field}' was not found.")
        current = current[part]
    if not isinstance(current, str) or not current.strip():
        raise ExternalSecretError(f"Vault field '{field}' is empty or not a string.")
    return current.strip()


def resolve_external_secret(reference: str) -> str:
    """Resolve one reference name to a non-empty secret value."""
    reference = (reference or "").strip()
    if not reference:
        raise ExternalSecretError("External secret reference is empty.")

    scope = None
    name = reference
    if "/" in reference:
        scope, name = reference.split("/", 1)
        if scope not in ("env", "file", "vault"):
            raise ExternalSecretError(
                f"Unsupported external secret provider '{scope}'. Use env/, file/, or vault/."
            )

    if scope == "vault":
        path, _, field = name.partition("#")
        if not path or not field:
            raise ExternalSecretError(
                "Vault references use vault/PATH#FIELD, for example vault/crm/hubspot#api_key."
            )
        return _read_vault(path, field)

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
