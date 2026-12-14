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

import json
import os
import re
from pathlib import Path
from typing import Any

_SECRET_REF_RE = re.compile(r"\$\{secret:([A-Za-z0-9][A-Za-z0-9_./#:-]{0,255})\}")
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


def _cfg(config: dict[str, Any] | None, key: str, fallback: str = "") -> str:
    if config and config.get(key):
        return str(config[key])
    return fallback


def _read_vault(path: str, field: str, config: dict[str, Any] | None = None) -> str:
    from urllib.parse import urlparse

    import httpx

    from app.config import get_settings

    settings = get_settings()
    addr = _cfg(config, "addr", settings.vault_addr).strip().rstrip("/")
    token = _cfg(config, "token", settings.vault_token).strip()
    if not addr or not token:
        raise ExternalSecretError("Vault is not configured.")
    parsed = urlparse(addr)
    if parsed.scheme == "http" and parsed.hostname not in ("localhost", "127.0.0.1", "::1"):
        raise ExternalSecretError("Vault address must use HTTPS unless it is localhost.")
    mount = _cfg(config, "mount", settings.vault_mount).strip("/")
    url = f"{addr}/v1/{mount}/data/{path.lstrip('/')}"
    headers = {"X-Vault-Token": token}
    namespace = _cfg(config, "namespace", settings.vault_namespace)
    if namespace:
        headers["X-Vault-Namespace"] = namespace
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


def _json_field(raw: str, field: str) -> str:
    try:
        value: Any = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ExternalSecretError(f"Secret is not JSON, so field '{field}' cannot be selected.") from exc
    for part in field.split("."):
        if not isinstance(value, dict) or part not in value:
            raise ExternalSecretError(f"Secret field '{field}' was not found.")
        value = value[part]
    if not isinstance(value, str) or not value.strip():
        raise ExternalSecretError(f"Secret field '{field}' is empty or not a string.")
    return value.strip()


def _read_aws(path: str, field: str, config: dict[str, Any] | None = None) -> str:
    try:
        import boto3
    except ImportError as exc:
        raise ExternalSecretError("AWS Secrets Manager SDK is not installed.") from exc
    from app.config import get_settings

    settings = get_settings()
    kwargs: dict[str, Any] = {}
    region = _cfg(config, "region", settings.aws_region)
    access_key = _cfg(config, "access_key_id", settings.aws_access_key_id)
    secret_key = _cfg(config, "secret_access_key", settings.aws_secret_access_key)
    if region:
        kwargs["region_name"] = region
    if access_key and secret_key:
        kwargs["aws_access_key_id"] = access_key
        kwargs["aws_secret_access_key"] = secret_key
    try:
        client = boto3.client("secretsmanager", **kwargs)
        response = client.get_secret_value(SecretId=path)
    except Exception as exc:
        raise ExternalSecretError("AWS Secrets Manager read failed.") from exc
    raw = response.get("SecretString")
    if raw is None and response.get("SecretBinary") is not None:
        import base64

        raw = base64.b64decode(response["SecretBinary"]).decode("utf-8")
    if not isinstance(raw, str) or not raw:
        raise ExternalSecretError(f"AWS secret '{path}' is empty.")
    return _json_field(raw, field) if field else raw


def _read_azure(path: str, field: str, config: dict[str, Any] | None = None) -> str:
    try:
        from azure.identity import ClientSecretCredential
        from azure.keyvault.secrets import SecretClient
    except ImportError as exc:
        raise ExternalSecretError("Azure Key Vault SDK is not installed.") from exc
    from app.config import get_settings

    settings = get_settings()
    tenant_id = _cfg(config, "tenant_id", settings.azure_tenant_id)
    client_id = _cfg(config, "client_id", settings.azure_client_id)
    client_secret = _cfg(config, "client_secret", settings.azure_client_secret)
    vault_url = _cfg(config, "vault_url", settings.azure_keyvault_url)
    if not (tenant_id and client_id and client_secret and vault_url):
        raise ExternalSecretError("Azure Key Vault is not configured.")
    try:
        credential = ClientSecretCredential(
            tenant_id=tenant_id,
            client_id=client_id,
            client_secret=client_secret,
        )
        client = SecretClient(vault_url=vault_url, credential=credential)
        raw = client.get_secret(path).value
    except Exception as exc:
        raise ExternalSecretError("Azure Key Vault read failed.") from exc
    if not isinstance(raw, str) or not raw:
        raise ExternalSecretError(f"Azure secret '{path}' is empty.")
    return _json_field(raw, field) if field else raw


def _read_gcp(path: str, field: str, config: dict[str, Any] | None = None) -> str:
    try:
        from google.cloud import secretmanager
    except ImportError as exc:
        raise ExternalSecretError("GCP Secret Manager SDK is not installed.") from exc
    from app.config import get_settings

    settings = get_settings()
    project_id = _cfg(config, "project_id", settings.gcp_project_id)
    name = path
    if not name.startswith("projects/"):
        if not project_id:
            raise ExternalSecretError("GCP project id is not configured.")
        name = f"projects/{project_id}/secrets/{path}/versions/latest"
    elif "/versions/" not in name:
        name = f"{name}/versions/latest"
    try:
        client = secretmanager.SecretManagerServiceClient()
        response = client.access_secret_version(request={"name": name})
        raw = response.payload.data.decode("utf-8")
    except Exception as exc:
        raise ExternalSecretError("GCP Secret Manager read failed.") from exc
    if not raw:
        raise ExternalSecretError(f"GCP secret '{path}' is empty.")
    return _json_field(raw, field) if field else raw


def _read_1password(vault: str, item: str, field: str, config: dict[str, Any] | None = None) -> str:
    try:
        from onepasswordconnectsdk.client import new_client
    except ImportError as exc:
        raise ExternalSecretError("1Password Connect SDK is not installed.") from exc
    from app.config import get_settings

    settings = get_settings()
    host = _cfg(config, "host", settings.onepassword_connect_host)
    token = _cfg(config, "token", settings.onepassword_connect_token)
    if not (host and token):
        raise ExternalSecretError("1Password Connect is not configured.")
    try:
        client = new_client(host, token)
        record = client.get_item(item, vault)
    except Exception as exc:
        raise ExternalSecretError("1Password item read failed.") from exc
    for candidate in getattr(record, "fields", []) or []:
        if field in (getattr(candidate, "id", None), getattr(candidate, "label", None)):
            value = getattr(candidate, "value", None)
            if value:
                return str(value)
    raise ExternalSecretError(f"1Password field '{field}' was not found.")


def _read_infisical(name: str, field: str, config: dict[str, Any] | None = None) -> str:
    try:
        from infisical_sdk import InfisicalSDKClient
    except ImportError as exc:
        raise ExternalSecretError("Infisical SDK is not installed.") from exc
    from app.config import get_settings

    settings = get_settings()
    host = _cfg(config, "host", settings.infisical_host)
    token = _cfg(config, "token", settings.infisical_token)
    if not token:
        raise ExternalSecretError("Infisical is not configured.")
    try:
        client = InfisicalSDKClient(host, token=token)
        secret = client.secrets.get_secret_by_name(
            name,
            _cfg(config, "environment", settings.infisical_environment),
            _cfg(config, "secret_path", settings.infisical_secret_path),
            project_id=_cfg(config, "project_id", settings.infisical_project_id),
        )
        raw = getattr(secret, "secret_value", None) or getattr(secret, "secretValue", None)
    except Exception as exc:
        raise ExternalSecretError("Infisical secret read failed.") from exc
    if not isinstance(raw, str) or not raw:
        raise ExternalSecretError(f"Infisical secret '{name}' is empty.")
    return _json_field(raw, field) if field else raw


def resolve_external_secret(reference: str, config: dict[str, Any] | None = None) -> str:
    """Resolve one reference name to a non-empty secret value."""
    reference = (reference or "").strip()
    if not reference:
        raise ExternalSecretError("External secret reference is empty.")

    scope = None
    name = reference
    if "/" in reference:
        scope, name = reference.split("/", 1)
        if scope not in ("env", "file", "vault", "aws", "azure", "gcp", "1password", "infisical"):
            raise ExternalSecretError(
                f"Unsupported external secret provider '{scope}'."
            )

    if scope == "vault":
        path, _, field = name.partition("#")
        if not path or not field:
            raise ExternalSecretError(
                "Vault references use vault/PATH#FIELD, for example vault/crm/hubspot#api_key."
            )
        return _read_vault(path, field, config)

    if scope in ("aws", "azure", "gcp", "infisical"):
        path, _, field = name.partition("#")
        if not path:
            raise ExternalSecretError(f"{scope} secret path is required.")
        if scope == "aws":
            return _read_aws(path, field, config)
        if scope == "azure":
            return _read_azure(path, field, config)
        if scope == "gcp":
            return _read_gcp(path, field, config)
        return _read_infisical(path, field, config)

    if scope == "1password":
        vault, _, rest = name.partition("/")
        item, _, field = rest.partition("#")
        if not vault or not item or not field:
            raise ExternalSecretError(
                "1Password references use 1password/VAULT/ITEM#FIELD."
            )
        return _read_1password(vault, item, field, config)

    value: str | None = None
    if scope in (None, "env"):
        value = os.environ.get(name)
    if (value is None or value == "") and scope in (None, "file"):
        value = _read_file(name)
    if value is None or value == "":
        raise ExternalSecretError(f"External secret '{reference}' is not configured.")
    return value


def resolve_refs(value: Any, workspace_configs: dict[str, dict[str, Any]] | None = None) -> Any:
    """Recursively replace ${secret:...} references in a decoded credential.

    ``workspace_configs`` maps provider names to workspace-scoped vault
    configuration; absent providers fall back to instance environment config.
    """
    if isinstance(value, str):
        def replace(match: re.Match[str]) -> str:
            reference = match.group(1)
            scope = reference.split("/", 1)[0] if "/" in reference else ""
            config = (workspace_configs or {}).get(scope)
            return resolve_external_secret(reference, config)

        return _SECRET_REF_RE.sub(replace, value)
    if isinstance(value, list):
        return [resolve_refs(item, workspace_configs) for item in value]
    if isinstance(value, dict):
        return {key: resolve_refs(item, workspace_configs) for key, item in value.items()}
    return value


def workspace_secret_configs(db: Any, workspace_id: str | None) -> dict[str, dict[str, Any]]:
    """Load decrypted provider configs for one workspace."""
    if db is None or not workspace_id:
        return {}
    try:
        from sqlalchemy import select

        from app.models import SecretVaultConfig
        from app.security.crypto import decrypt_text

        rows = db.scalars(
            select(SecretVaultConfig).where(SecretVaultConfig.workspace_id == workspace_id)
        ).all()
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            try:
                parsed = json.loads(decrypt_text(row.config_encrypted))
                if isinstance(parsed, dict):
                    out[row.provider] = parsed
            except Exception:
                continue
        return out
    except Exception:
        return {}


def has_refs(value: Any) -> bool:
    if isinstance(value, str):
        return bool(_SECRET_REF_RE.search(value))
    if isinstance(value, list):
        return any(has_refs(item) for item in value)
    if isinstance(value, dict):
        return any(has_refs(item) for item in value.values())
    return False
