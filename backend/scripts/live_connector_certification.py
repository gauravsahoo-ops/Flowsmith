"""Reusable live connector certification harness.

This probe executes real, read-only requests against public APIs and
config-supplied enterprise credentials, then publishes machine-readable and
human-readable evidence. It is deliberately strict:

* A PASS requires a real request and a validated response shape. Empty or
  malformed responses are FAIL, never PASS.
* Missing credentials produce SKIPPED with a reason. They never become PASS.
* Network and provider errors produce FAIL (or SKIPPED when the connector
  reports that required configuration/dependencies are absent) with a
  sanitized reason.
* Evidence stores the target host only - never a URL, query string, token,
  cookie, password, Authorization value, or credential value.

Contract and mock suites are not live certification. Only an executed probe
with a validated provider response is evidence of live behavior.

Usage (from the repository root):

    .venv\\Scripts\\python.exe backend\\scripts\\live_connector_certification.py --all-public
    .venv\\Scripts\\python.exe backend\\scripts\\live_connector_certification.py --connector github --config cert.json
    .venv\\Scripts\\python.exe backend\\scripts\\live_connector_certification.py --all-public --dry-run

Credentials file (JSON or YAML). Values may use ``${ENV_VAR}`` placeholders:

    {
      "connectors": {
        "github": {"credentials": {"access_token": "${GITHUB_TOKEN}"}},
        "salesforce": {
          "credentials": {
            "instance_url": "https://example.my.salesforce.com",
            "access_token": "${SALESFORCE_ACCESS_TOKEN}"
          }
        }
      }
    }

Enterprise probes are fixed, read-only checks (connector ``test_connection``
or a native read operation). They are never write operations.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Mapping, Protocol, Sequence, cast
from urllib.parse import urlsplit

HARNESS_VERSION = "1.0.0"
SCHEMA_VERSION = "1.0.0"

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
DEFAULT_REPORT = REPO_ROOT / "docs" / "audit" / "live_connector_certification.json"
DEFAULT_MARKDOWN = REPO_ROOT / "docs" / "LIVE_CONNECTOR_CERTIFICATION.md"

PUBLIC_SUITE: tuple[str, ...] = (
    "httpbin",
    "dummy_json",
    "frankfurter",
    "json_placeholder",
    "open_meteo",
    "open_meteo_air",
    "open_meteo_climate",
    "open_meteo_elevation",
    "open_meteo_ensemble",
    "open_meteo_flood",
    "open_meteo_historical_weather",
    "open_meteo_marine",
    "open_meteo_seasonal",
    "open_notify",
    "poke_api",
    "coin_gecko",
)

# ---------------------------------------------------------------------------
# Probe specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProbeSpec:
    """A fixed, read-only certification probe for one connector.

    ``mode`` is one of:

    - ``operation``: call ``op_execute(operation, params, credentials)`` and
      validate the response body.
    - ``test_connection``: call the connector's own ``test_connection``
      (every enterprise probe below is a documented read-only probe).
    - ``health_check``: call the connector's own live ``op_health_check``
      after ``connect`` (S3 ListBuckets).
    """

    connector_key: str
    operation: str
    params: Mapping[str, Any] = field(default_factory=dict)
    expected_keys: tuple[str, ...] = ()
    mode: str = "operation"
    public: bool = False
    auth: str = "none"
    required_groups: tuple[tuple[str, ...], ...] = ()
    target_host: str = ""
    host_from_credentials: str = ""
    note: str = ""


PUBLIC_PROBES: dict[str, ProbeSpec] = {
    "httpbin": ProbeSpec(
        connector_key="httpbin",
        operation="get_json",
        expected_keys=("slideshow",),
        public=True,
        target_host="httpbin.org",
    ),
    "dummy_json": ProbeSpec(
        connector_key="dummy_json",
        operation="listproducts",
        params={"limit": 1},
        expected_keys=("products", "total"),
        public=True,
        target_host="dummyjson.com",
    ),
    "frankfurter": ProbeSpec(
        connector_key="frankfurter",
        operation="get_latest",
        expected_keys=("base", "date", "rates"),
        public=True,
        target_host="api.frankfurter.dev",
    ),
    "json_placeholder": ProbeSpec(
        connector_key="json_placeholder",
        operation="getpost",
        params={"id": 1},
        expected_keys=("id", "title"),
        public=True,
        target_host="jsonplaceholder.typicode.com",
    ),
    "open_meteo": ProbeSpec(
        connector_key="open_meteo",
        operation="get_v1_forecast",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "current": "temperature_2m",
        },
        expected_keys=("latitude", "current"),
        public=True,
        target_host="api.open-meteo.com",
    ),
    "open_meteo_air": ProbeSpec(
        connector_key="open_meteo_air",
        operation="get_v1_air_quality",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "current": "pm10",
        },
        expected_keys=("latitude", "current"),
        public=True,
        target_host="air-quality-api.open-meteo.com",
    ),
    "open_meteo_climate": ProbeSpec(
        connector_key="open_meteo_climate",
        operation="get_v1_climate",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "start_date": "2024-01-01",
            "end_date": "2024-01-02",
            "daily": "temperature_2m_max",
        },
        expected_keys=("latitude", "daily"),
        public=True,
        target_host="climate-api.open-meteo.com",
    ),
    "open_meteo_elevation": ProbeSpec(
        connector_key="open_meteo_elevation",
        operation="get_v1_elevation",
        params={"latitude": 52.52, "longitude": 13.41},
        expected_keys=("elevation",),
        public=True,
        target_host="api.open-meteo.com",
    ),
    "open_meteo_ensemble": ProbeSpec(
        connector_key="open_meteo_ensemble",
        operation="get_v1_ensemble",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "hourly": "temperature_2m",
            # The ensemble endpoint rejects the default "best_match" model.
            "models": "icon_seamless",
        },
        expected_keys=("latitude", "hourly"),
        public=True,
        target_host="ensemble-api.open-meteo.com",
    ),
    "open_meteo_flood": ProbeSpec(
        connector_key="open_meteo_flood",
        operation="get_v1_flood",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "daily": "river_discharge",
        },
        expected_keys=("latitude", "daily"),
        public=True,
        target_host="flood-api.open-meteo.com",
    ),
    "open_meteo_historical_weather": ProbeSpec(
        connector_key="open_meteo_historical_weather",
        operation="get_v1_archive",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "start_date": "2024-01-01",
            "end_date": "2024-01-02",
            "daily": "temperature_2m_max",
        },
        expected_keys=("latitude", "daily"),
        public=True,
        target_host="archive-api.open-meteo.com",
    ),
    "open_meteo_marine": ProbeSpec(
        connector_key="open_meteo_marine",
        operation="get_v1_marine",
        params={
            "latitude": 54.0,
            "longitude": 10.0,
            "hourly": "wave_height",
        },
        expected_keys=("latitude", "hourly"),
        public=True,
        target_host="marine-api.open-meteo.com",
    ),
    "open_meteo_seasonal": ProbeSpec(
        connector_key="open_meteo_seasonal",
        operation="get_v1_seasonal",
        params={
            "latitude": 52.52,
            "longitude": 13.41,
            "daily": "temperature_2m_max",
        },
        expected_keys=("latitude", "daily"),
        public=True,
        target_host="seasonal-api.open-meteo.com",
    ),
    "open_notify": ProbeSpec(
        connector_key="open_notify",
        operation="astros",
        expected_keys=("people", "number"),
        public=True,
        target_host="api.open-notify.org",
    ),
    "poke_api": ProbeSpec(
        connector_key="poke_api",
        # The native connector forwards path params as query params; PokeAPI's
        # edge rejects the otherwise-valid ?id=... form with HTTP 403. A
        # list read with a small limit is the safe certification operation.
        operation="pokemon_list",
        params={"limit": 1},
        expected_keys=("count", "results"),
        public=True,
        target_host="pokeapi.co",
    ),
    "coin_gecko": ProbeSpec(
        connector_key="coin_gecko",
        operation="ping_server",
        expected_keys=("gecko_says",),
        public=True,
        auth="api_key (x-cg-demo-api-key header per native connector spec)",
        required_groups=(("api_key",),),
        target_host="api.coingecko.com",
        note="The native CoinGecko connector requires an api_key credential.",
    ),
}


ENTERPRISE_PROBES: dict[str, ProbeSpec] = {
    "salesforce": ProbeSpec(
        connector_key="salesforce",
        operation="test_connection",
        mode="test_connection",
        auth="oauth2 (access token or client credentials/refresh flow)",
        required_groups=(
            ("access_token", "instance_url"),
            ("client_id", "client_secret", "username", "password"),
            ("client_id", "client_secret", "refresh_token"),
        ),
        target_host="login.salesforce.com",
        host_from_credentials="instance_url",
    ),
    "hubspot": ProbeSpec(
        connector_key="hubspot",
        operation="test_connection",
        mode="test_connection",
        auth="private app token or oauth2",
        required_groups=(
            ("private_token",),
            ("access_token",),
            ("refresh_token",),
        ),
        target_host="api.hubapi.com",
    ),
    "aws_iam": ProbeSpec(
        connector_key="aws_iam",
        operation="list_users",
        mode="operation",
        auth="aws sigv4 (access_key_id + secret_access_key)",
        required_groups=(("access_key_id", "secret_access_key"),),
        target_host="iam.amazonaws.com",
    ),
    "s3": ProbeSpec(
        connector_key="s3",
        operation="health_check",
        mode="health_check",
        auth="aws sigv4 (access_key_id + secret_access_key)",
        required_groups=(("access_key_id", "secret_access_key"),),
        target_host="s3.amazonaws.com",
        host_from_credentials="endpoint_url",
    ),
    "postgres": ProbeSpec(
        connector_key="postgres",
        operation="test_connection",
        mode="test_connection",
        auth="connection string (dsn)",
        required_groups=(("dsn",),),
        target_host="postgresql",
        host_from_credentials="dsn",
    ),
    "mysql": ProbeSpec(
        connector_key="mysql",
        operation="test_connection",
        mode="test_connection",
        auth="connection string (dsn)",
        required_groups=(("dsn",),),
        target_host="mysql",
        host_from_credentials="dsn",
    ),
    "mongodb": ProbeSpec(
        connector_key="mongodb",
        operation="test_connection",
        mode="test_connection",
        auth="connection uri",
        required_groups=(("uri",),),
        target_host="mongodb",
        host_from_credentials="uri",
    ),
    "redis": ProbeSpec(
        connector_key="redis",
        operation="test_connection",
        mode="test_connection",
        auth="connection uri",
        required_groups=(("uri",),),
        target_host="redis",
        host_from_credentials="uri",
    ),
    "slack": ProbeSpec(
        connector_key="slack",
        operation="test_connection",
        mode="test_connection",
        auth="bot token",
        required_groups=(("bot_token",),),
        target_host="slack.com",
    ),
    "jira": ProbeSpec(
        connector_key="jira",
        operation="test_connection",
        mode="test_connection",
        auth="site url + email + api token (basic auth)",
        required_groups=(("site_url", "email", "api_token"),),
        target_host="atlassian.net",
        host_from_credentials="site_url",
    ),
    "github": ProbeSpec(
        connector_key="github",
        operation="test_connection",
        mode="test_connection",
        auth="personal access token",
        required_groups=(("access_token",),),
        target_host="api.github.com",
    ),
    "stripe": ProbeSpec(
        connector_key="stripe",
        operation="test_connection",
        mode="test_connection",
        auth="secret key",
        required_groups=(("secret_key",),),
        target_host="api.stripe.com",
    ),
    "dynamics_crm": ProbeSpec(
        connector_key="dynamics_crm",
        operation="test_connection",
        mode="test_connection",
        auth="oauth2 (access token + instance url)",
        required_groups=(("access_token", "instance_url"),),
        target_host="configured Dynamics 365 host",
        host_from_credentials="instance_url",
    ),
    "airtable": ProbeSpec(
        connector_key="airtable",
        operation="test_connection",
        mode="test_connection",
        auth="personal access token",
        required_groups=(("personal_access_token",),),
        target_host="api.airtable.com",
    ),
    "notion": ProbeSpec(
        connector_key="notion",
        operation="test_connection",
        mode="test_connection",
        auth="integration token",
        required_groups=(("integration_token",),),
        target_host="api.notion.com",
    ),
    "openai": ProbeSpec(
        connector_key="openai",
        operation="test_connection",
        mode="test_connection",
        auth="api key",
        required_groups=(("api_key",),),
        target_host="api.openai.com",
    ),
    "twilio": ProbeSpec(
        connector_key="twilio",
        operation="test_connection",
        mode="test_connection",
        auth="account sid + auth token",
        required_groups=(("account_sid", "auth_token"),),
        target_host="api.twilio.com",
    ),
    "zendesk": ProbeSpec(
        connector_key="zendesk",
        operation="test_connection",
        mode="test_connection",
        auth="api token (subdomain + email)",
        required_groups=(("subdomain", "email", "api_token"),),
        target_host="zendesk.com",
    ),
    "servicenow": ProbeSpec(
        connector_key="servicenow",
        operation="test_connection",
        mode="test_connection",
        auth="instance + username + password",
        required_groups=(("instance", "username", "password"),),
        target_host="service-now.com",
        host_from_credentials="instance",
    ),
    "pagerduty": ProbeSpec(
        connector_key="pagerduty",
        operation="test_connection",
        mode="test_connection",
        auth="api token",
        required_groups=(("api_token",),),
        target_host="api.pagerduty.com",
    ),
    "clickup": ProbeSpec(
        connector_key="clickup",
        operation="test_connection",
        mode="test_connection",
        auth="api key",
        required_groups=(("api_key",),),
        target_host="api.clickup.com",
    ),
    "linear": ProbeSpec(
        connector_key="linear",
        operation="test_connection",
        mode="test_connection",
        auth="api key",
        required_groups=(("api_key",),),
        target_host="api.linear.app",
    ),
    "emmas_diary": ProbeSpec(
        connector_key="emmas_diary",
        operation="test_connection",
        mode="test_connection",
        auth="api key (AuthKey header, node parameter; no stored credential)",
        required_groups=(("api_key",),),
        target_host="stagingeapi.emmasdiary.co.uk",
        note="Read-only POST {} auth probe; HTTP 422 with a valid AuthKey confirms auth without creating a product.",
    ),
}

ALL_PROBES: dict[str, ProbeSpec] = {**PUBLIC_PROBES, **ENTERPRISE_PROBES}

# Control keys in a connector config entry that are not credentials.
_CONFIG_CONTROL_KEYS = frozenset(
    {"credentials", "operation", "params", "payload", "body", "note", "description"}
)


# ---------------------------------------------------------------------------
# Redaction
# ---------------------------------------------------------------------------

REDACTED = "***REDACTED***"

# Keys whose values must never be written to evidence or logs. The list is
# intentionally narrower than "contains key" so ordinary response fields are
# preserved.
_SENSITIVE_KEY_MARKERS = (
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "refresh_token",
    "auth_token",
    "authorization",
    "cookie",
    "credential",
    "private_key",
    "access_key",
    "session_token",
    "session_id",
    "client_secret",
    "signature",
)

_JSON_SECRET_RE = re.compile(
    r'(?i)("(?:[^"]*(?:api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|'
    r'auth[_-]?token|token|secret|password|passwd|client[_-]?secret|'
    r'private[_-]?key|authorization|cookie|credential)[^"]*)"\s*:\s*)"[^"]*"'
)
_KV_SECRET_RE = re.compile(
    r"(?i)\b(authorization|proxy-authorization|cookie|set-cookie|x-api-key|"
    r"x-auth-token|api[_-]?key|apikey|access[_-]?token|refresh[_-]?token|"
    r"auth[_-]?token|token|secret|password|passwd|client[_-]?secret|"
    r"private[_-]?key|session[_-]?token|session[_-]?id|credential)"
    r"\b\s*[:=]\s*['\"]?([^\s'\"&,;]+)"
)
_BEARER_RE = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")
_BASIC_RE = re.compile(r"(?i)\bBasic\s+[A-Za-z0-9+/=]{8,}")
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]+ PRIVATE KEY-----.*?-----END [A-Z ]+ PRIVATE KEY-----",
    re.DOTALL,
)
_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_KNOWN_TOKEN_PATTERNS = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bsk_live_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\brk_live_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bxapp-[A-Za-z0-9-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bASIA[0-9A-Z]{16}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bSG\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"\bnpm_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
)


def _is_sensitive_key(key: str) -> bool:
    lowered = str(key).lower()
    return any(marker in lowered for marker in _SENSITIVE_KEY_MARKERS)


def _sanitize_url(raw: str) -> str:
    """Return scheme://host only - no userinfo, path, query, or fragment.

    Provider errors can include request paths that carry webhook tokens, so
    evidence keeps only the host.
    """
    try:
        parts = urlsplit(raw)
    except Exception:
        return "[url]"
    host = (parts.hostname or "").strip().lower()
    if not host:
        return "[url]"
    return f"{parts.scheme}://{host}"


def redact_text(value: Any) -> str:
    """Redact secrets and URL query strings from arbitrary text."""
    text = str(value)
    text = _URL_RE.sub(lambda m: _sanitize_url(m.group(0)), text)
    text = _PRIVATE_KEY_RE.sub(REDACTED, text)
    text = _JSON_SECRET_RE.sub(lambda m: f'{m.group(1)}"{REDACTED}"', text)
    # Redact scheme credentials before the generic key/value rule so
    # "Authorization: Bearer <token>" cannot leave the token behind.
    text = _BEARER_RE.sub(f"Bearer {REDACTED}", text)
    text = _BASIC_RE.sub(f"Basic {REDACTED}", text)
    text = _KV_SECRET_RE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    for pattern in _KNOWN_TOKEN_PATTERNS:
        text = pattern.sub(REDACTED, text)
    return text


def redact_value(value: Any, *, _depth: int = 0) -> Any:
    """Recursively redact secrets for JSON/Markdown evidence."""
    if _depth > 12:
        return REDACTED
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for key, item in value.items():
            safe_key = redact_text(key)
            if _is_sensitive_key(str(key)):
                out[safe_key] = REDACTED
            else:
                out[safe_key] = redact_value(item, _depth=_depth + 1)
        return out
    if isinstance(value, (list, tuple)):
        return [redact_value(item, _depth=_depth + 1) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def sanitize_error_message(value: Any, *, max_len: int = 320) -> str:
    """Return one safe line of error text for evidence/logs."""
    text = redact_text(value)
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text or "request failed"


def host_only(value: Any) -> str | None:
    """Extract a lowercase host from a URL/hostname without path or query."""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if "://" in raw:
        try:
            host = urlsplit(raw).hostname
        except Exception:
            return None
    else:
        candidate = raw.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
        if "@" in candidate:
            candidate = candidate.rsplit("@", 1)[1]
        # Strip a port (hostnames only; certification probes do not use IPv6
        # literals).
        if candidate.count(":") == 1:
            candidate = candidate.split(":", 1)[0]
        host = candidate
    host = (host or "").strip().strip("[]").lower()
    if not host:
        return None
    if not re.fullmatch(r"[a-z0-9](?:[a-z0-9._-]{0,251}[a-z0-9])?", host):
        return None
    return host


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------


class ConfigError(ValueError):
    """A credentials file could not be used safely."""


_ENV_PLACEHOLDER_RE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")


def _expand_env(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    if isinstance(value, str):
        match = _ENV_PLACEHOLDER_RE.match(value.strip())
        if match:
            return os.environ.get(match.group(1), "")
    return value


def _safe_parse_error(path: Path, exc: Exception) -> ConfigError:
    """Build a parse error that never echoes file contents/secrets."""
    if isinstance(exc, json.JSONDecodeError):
        return ConfigError(
            f"invalid JSON in {path.name} at line {exc.lineno}, column {exc.colno}: {exc.msg}"
        )
    line = getattr(getattr(exc, "problem_mark", None), "line", None)
    problem = getattr(exc, "problem", None)
    if line is not None:
        detail = f" at line {line + 1}" if isinstance(line, int) else ""
        return ConfigError(f"invalid YAML in {path.name}{detail}: {problem or 'parse error'}")
    return ConfigError(f"could not parse {path.name} as JSON or YAML ({type(exc).__name__})")


def load_config(path: str | Path | None) -> dict[str, Any]:
    """Load and validate a JSON/YAML credential file.

    Returns a mapping of connector key -> entry. Top-level ``connectors`` is
    unwrapped when present. ``${ENV_VAR}`` placeholders are expanded.
    """
    if path is None:
        return {}
    config_path = Path(path)
    if not config_path.is_file():
        raise ConfigError(f"config file not found: {config_path}")
    try:
        text = config_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ConfigError(f"could not read config file {config_path.name}: {exc.__class__.__name__}") from exc

    suffix = config_path.suffix.lower()
    try:
        if suffix == ".json":
            data = json.loads(text)
        elif suffix in (".yaml", ".yml"):
            try:
                import yaml  # type: ignore[import-not-found]
            except ImportError as exc:  # pragma: no cover - PyYAML is installed
                raise ConfigError("PyYAML is required to read a YAML credential file.") from exc
            data = yaml.safe_load(text)
        else:
            try:
                data = json.loads(text)
            except json.JSONDecodeError:
                try:
                    import yaml  # type: ignore[import-not-found]
                except ImportError as exc:  # pragma: no cover
                    raise ConfigError("PyYAML is required to read a YAML credential file.") from exc
                data = yaml.safe_load(text)
    except ConfigError:
        raise
    except Exception as exc:
        raise _safe_parse_error(config_path, exc) from None

    if data is None:
        data = {}
    if not isinstance(data, dict):
        raise ConfigError(f"top-level {config_path.name} content must be a mapping/object")
    if isinstance(data.get("connectors"), dict):
        data = data["connectors"]
    return _expand_env(data)


def get_config_entry(config: Mapping[str, Any], connector_key: str) -> dict[str, Any] | None:
    entry = config.get(connector_key)
    if entry is None:
        connectors = config.get("connectors")
        if isinstance(connectors, Mapping):
            entry = connectors.get(connector_key)
    if entry is None:
        return None
    if not isinstance(entry, Mapping):
        raise ConfigError(f"config entry for '{connector_key}' must be a mapping/object")
    return dict(entry)


def extract_credentials(entry: Mapping[str, Any] | None) -> dict[str, Any]:
    """Return credential key/value pairs from a connector config entry."""
    if not entry:
        return {}
    nested = entry.get("credentials")
    if isinstance(nested, Mapping):
        return dict(nested)
    return {k: v for k, v in entry.items() if k not in _CONFIG_CONTROL_KEYS}


def has_value(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (dict, list, tuple, set)):
        return bool(value)
    return True


def satisfied_groups(
    credentials: Mapping[str, Any], groups: Sequence[Sequence[str]]
) -> tuple[bool, tuple[str, ...]]:
    """Return (is_satisfied, missing_fields_for_the_best_group)."""
    if not groups:
        return any(has_value(v) for v in credentials.values()), ()
    best_missing: tuple[str, ...] | None = None
    for group in groups:
        missing = tuple(name for name in group if not has_value(credentials.get(name)))
        if not missing:
            return True, ()
        if best_missing is None or len(missing) < len(best_missing):
            best_missing = missing
    return False, best_missing or ()


def describe_required(groups: Sequence[Sequence[str]]) -> str:
    if not groups:
        return "at least one credential value"
    return "one of: " + " OR ".join("+".join(group) for group in groups)


# ---------------------------------------------------------------------------
# Metadata / planning
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ConnectorMeta:
    connector_key: str
    display_name: str
    implementation_kind: str
    auth_requirement: str


@dataclass
class PlannedCheck:
    probe: ProbeSpec
    meta: ConnectorMeta
    credentials: dict[str, Any] = field(default_factory=dict, repr=False)
    credential_status: str = "not_required"
    skip_reason: str | None = None

    @property
    def connector_key(self) -> str:
        return self.probe.connector_key

    @property
    def target_host(self) -> str:
        return resolve_target_host(self.probe, self.credentials, self.meta)


def resolve_target_host(
    probe: ProbeSpec, credentials: Mapping[str, Any], meta: ConnectorMeta | None = None
) -> str:
    """Return the host that will be contacted (never a URL with secrets)."""
    if probe.host_from_credentials:
        candidate = credentials.get(probe.host_from_credentials)
        candidate_host = host_only(candidate)
        if candidate_host:
            return candidate_host
    # Zendesk stores a bare subdomain; build the public host without secrets.
    if probe.connector_key == "zendesk":
        subdomain = str(credentials.get("subdomain") or "").strip().lower()
        if re.fullmatch(r"[a-z0-9][a-z0-9-]{1,62}", subdomain):
            return f"{subdomain}.zendesk.com"
    if probe.connector_key == "s3":
        region = str(credentials.get("region") or "us-east-1").strip().lower()
        if re.fullmatch(r"[a-z0-9-]{2,32}", region):
            return "s3.amazonaws.com" if region == "us-east-1" else f"s3.{region}.amazonaws.com"
    return probe.target_host or (meta.connector_key if meta else probe.connector_key)


def _infer_implementation_kind(
    connector_key: str, definition: Any, instance: Any
) -> str:
    explicit = getattr(instance, "implementation_kind", None)
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    metadata = getattr(definition, "metadata", {}) or {}
    explicit = metadata.get("implementation") or metadata.get("implementation_kind")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()
    module = type(instance).__module__ if instance is not None else ""
    if ".generated." in module or connector_key.startswith("gen_"):
        return "generated"
    return "native"


def _infer_auth_requirement(definition: Any, fallback: str) -> str:
    # The probe table carries the human-meaningful auth contract. Registry
    # credential type names ("salesforce", "s3") are used only when the
    # probe has no description of its own.
    if fallback and fallback.strip().lower() not in {"", "none"}:
        return fallback
    credential_types = getattr(definition, "credential_types", {}) or {}
    operations = getattr(definition, "operations", {}) or {}
    required = {
        op.credential_require
        for op in operations.values()
        if getattr(op, "credential_require", None)
    }
    if required:
        return ", ".join(sorted(str(item) for item in required))
    if credential_types:
        return ", ".join(sorted(str(key) for key in credential_types))
    return fallback or "none"


def load_connector_metadata(connector_keys: Sequence[str]) -> dict[str, ConnectorMeta]:
    """Read display names/implementation kinds from the live registry."""
    if str(BACKEND_ROOT) not in sys.path:
        sys.path.insert(0, str(BACKEND_ROOT))
    from app.connectors import get_registry, register_builtin_connectors

    register_builtin_connectors()
    registry = get_registry()
    out: dict[str, ConnectorMeta] = {}
    for key in connector_keys:
        definition = registry.get_definition(key)
        instance = registry.get(key)
        if definition is None or instance is None:
            raise KeyError(f"connector '{key}' is not registered")
        probe = ALL_PROBES.get(key)
        fallback_auth = probe.auth if probe else "none"
        out[key] = ConnectorMeta(
            connector_key=key,
            display_name=definition.display_name,
            implementation_kind=_infer_implementation_kind(key, definition, instance),
            auth_requirement=_infer_auth_requirement(definition, fallback_auth),
        )
    return out


def build_planned_checks(
    probes: Sequence[ProbeSpec],
    config: Mapping[str, Any] | None = None,
    metadata: Mapping[str, ConnectorMeta] | None = None,
) -> list[PlannedCheck]:
    """Plan probes without making any network request."""
    config = config or {}
    if metadata is None:
        metadata = load_connector_metadata([p.connector_key for p in probes])
    plans: list[PlannedCheck] = []
    for probe in probes:
        meta = metadata.get(probe.connector_key)
        if meta is None:
            raise KeyError(f"missing metadata for connector '{probe.connector_key}'")
        try:
            entry = get_config_entry(config, probe.connector_key)
        except ConfigError as exc:
            plans.append(
                PlannedCheck(
                    probe=probe,
                    meta=meta,
                    credential_status="invalid",
                    skip_reason=str(exc),
                )
            )
            continue
        credentials = extract_credentials(entry)

        if entry is None:
            if probe.mode == "operation" and not probe.public and probe.required_groups:
                plans.append(
                    PlannedCheck(
                        probe=probe,
                        meta=meta,
                        credential_status="missing",
                        skip_reason=(
                            f"no credential configuration provided for '{probe.connector_key}'; "
                            f"expected {describe_required(probe.required_groups)} "
                            f"(use --config)"
                        ),
                    )
                )
                continue
            if probe.required_groups:
                plans.append(
                    PlannedCheck(
                        probe=probe,
                        meta=meta,
                        credential_status="missing",
                        skip_reason=(
                            f"no credential configuration provided for '{probe.connector_key}'; "
                            f"connector requires {describe_required(probe.required_groups)} "
                            "(use --config; the probe was not run)"
                        ),
                    )
                )
                continue
            plans.append(
                PlannedCheck(
                    probe=probe,
                    meta=meta,
                    credentials=credentials,
                    credential_status="not_required",
                )
            )
            continue

        if probe.required_groups:
            ok, missing = satisfied_groups(credentials, probe.required_groups)
            if not ok:
                plans.append(
                    PlannedCheck(
                        probe=probe,
                        meta=meta,
                        credentials=credentials,
                        credential_status="incomplete",
                        skip_reason=(
                            f"credential configuration for '{probe.connector_key}' is incomplete; "
                            f"missing {', '.join(missing)}; expected "
                            f"{describe_required(probe.required_groups)}"
                        ),
                    )
                )
                continue
        elif not any(has_value(v) for v in credentials.values()):
            plans.append(
                PlannedCheck(
                    probe=probe,
                    meta=meta,
                    credentials=credentials,
                    credential_status="incomplete",
                    skip_reason=(
                        f"credential configuration for '{probe.connector_key}' contains no values"
                    ),
                )
            )
            continue

        plans.append(
            PlannedCheck(
                probe=probe,
                meta=meta,
                credentials=credentials,
                credential_status="configured",
            )
        )
    return plans


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


class ProbeExecutor(Protocol):
    async def test_connection(
        self, connector_key: str, credentials: Mapping[str, Any], timeout: float
    ) -> Any: ...

    async def execute_operation(
        self,
        connector_key: str,
        operation: str,
        params: Mapping[str, Any],
        credentials: Mapping[str, Any],
        timeout: float,
    ) -> Any: ...

    async def health_check(
        self, connector_key: str, credentials: Mapping[str, Any], timeout: float
    ) -> Any: ...


class RegistryProbeExecutor:
    """Execute probes through the real connector registry."""

    def __init__(self) -> None:
        if str(BACKEND_ROOT) not in sys.path:
            sys.path.insert(0, str(BACKEND_ROOT))
        from app.connectors import get_registry, register_builtin_connectors

        register_builtin_connectors()
        self._registry = get_registry()

    def _connector(self, connector_key: str) -> Any:
        connector = self._registry.get(connector_key)
        if connector is None:
            raise LookupError(f"connector '{connector_key}' is not registered")
        return connector

    async def test_connection(
        self, connector_key: str, credentials: Mapping[str, Any], timeout: float
    ) -> Any:
        connector = self._connector(connector_key)
        probe: Any = getattr(connector, "test_connection", None)
        if not callable(probe):
            raise NotImplementedError(
                f"connector '{connector_key}' has no live test_connection probe"
            )
        return await cast(Awaitable[Any], probe(dict(credentials)))

    async def execute_operation(
        self,
        connector_key: str,
        operation: str,
        params: Mapping[str, Any],
        credentials: Mapping[str, Any],
        timeout: float,
    ) -> Any:
        connector = self._connector(connector_key)
        # Native batch connectors (VendorRESTConnector / AwsRESTConnector)
        # accept a {"params": {...}} envelope; OpenAPI-generated connectors
        # read their arguments from the top level. Adapt to the real runtime
        # instead of assuming one shape.
        payload: dict[str, Any] = dict(params)
        if hasattr(connector, "spec"):
            payload = {"params": dict(params)}
        return await connector.op_execute(
            operation,
            payload,
            {"credentials": {connector_key: dict(credentials)}},
        )

    async def health_check(
        self, connector_key: str, credentials: Mapping[str, Any], timeout: float
    ) -> Any:
        connector = self._connector(connector_key)
        await connector.connect(dict(credentials))
        try:
            check = await connector.op_health_check()
        finally:
            try:
                await connector.disconnect()
            except Exception:
                pass
        healthy = bool(getattr(check, "healthy", False))
        message = str(getattr(check, "message", "") or "")
        return {"ok": healthy, "message": message}


def _shape_of(value: Any, *, _depth: int = 0) -> Any:
    """Describe a response's structure without storing values."""
    if _depth > 2:
        return {"type": type(value).__name__}
    if isinstance(value, dict):
        keys = sorted(str(k) for k in value.keys())[:20]
        shape: dict[str, Any] = {"type": "object", "keys": keys}
        if "data" in value:
            shape["data"] = _shape_of(value.get("data"), _depth=_depth + 1)
        return shape
    if isinstance(value, (list, tuple)):
        return {"type": "array", "length": len(value)}
    if isinstance(value, str):
        return {"type": "string", "length": len(value)}
    if value is None:
        return {"type": "null"}
    return {"type": type(value).__name__}


def _error_class(exc: BaseException) -> str:
    code = getattr(exc, "code", None)
    code = getattr(code, "value", code)
    if isinstance(code, str) and code:
        return code.removeprefix("CONNECTOR_")
    name = type(exc).__name__
    if name in {"TimeoutError", "CancelledError"}:
        return "TIMEOUT"
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).upper()


_CONFIG_HINTS = re.compile(
    r"(?i)\b(missing|requires?|not configured|no .*credential|credential.*(?:missing|required)|"
    r"needs? a .*credential|install|optional dependency|package)\b"
)
_AUTH_HINTS = re.compile(r"(?i)(\b401\b|unauthori[sz]ed|authentication|invalid .*token|access token)")
_FORBIDDEN_HINTS = re.compile(r"(?i)(\b403\b|forbidden|permission)")
_NOT_FOUND_HINTS = re.compile(r"(?i)(\b404\b|not found)")
_RATE_HINTS = re.compile(r"(?i)(\b429\b|rate.?limit|too many requests)")
_TIMEOUT_HINTS = re.compile(r"(?i)(timed?\s*out|timeout|deadline exceeded)")
_UNAVAILABLE_HINTS = re.compile(
    r"(?i)(\b5\d\d\b|unavailable|connection|network|dns|resolve|unreachable|refused|ssl|tls)"
)


def classify_failure_reason(reason: str, exc_class: str = "") -> str:
    """Normalize a provider/connector failure into a stable error class."""
    if exc_class and re.fullmatch(r"[A-Z][A-Z0-9_]*", exc_class):
        return exc_class
    if _CONFIG_HINTS.search(reason):
        return "NOT_CONFIGURED"
    if _AUTH_HINTS.search(reason):
        return "AUTH_FAILED"
    if _FORBIDDEN_HINTS.search(reason):
        return "FORBIDDEN"
    if _NOT_FOUND_HINTS.search(reason):
        return "NOT_FOUND"
    if _RATE_HINTS.search(reason):
        return "RATE_LIMITED"
    if _TIMEOUT_HINTS.search(reason):
        return "TIMEOUT"
    if _UNAVAILABLE_HINTS.search(reason):
        return "UNAVAILABLE"
    return exc_class or "PROVIDER_ERROR"


def _http_status_error_class(status: int) -> str:
    if status in (401, 403):
        return "AUTH_FAILED"
    if status == 404:
        return "NOT_FOUND"
    if status == 429:
        return "RATE_LIMITED"
    if status >= 500:
        return "UNAVAILABLE"
    return "BAD_REQUEST"


def _validate_operation_result(
    result: Any, expected_keys: Sequence[str]
) -> tuple[bool, int | None, str | None, Any, str]:
    """Validate a public connector response without inventing success."""
    if not isinstance(result, dict):
        return (
            False,
            None,
            f"unexpected response type: {type(result).__name__}",
            _shape_of(result),
            "INVALID_RESPONSE",
        )

    http_status: int | None = None
    payload: Any = result
    if "success" in result or ("status_code" in result and "data" in result):
        if result.get("success") is not True:
            return (
                False,
                None,
                "connector did not report success=true",
                _shape_of(result),
                "INVALID_RESPONSE",
            )
        raw_status = result.get("status_code")
        if isinstance(raw_status, int):
            http_status = raw_status
            if raw_status < 200 or raw_status >= 300:
                return (
                    False,
                    http_status,
                    f"provider returned HTTP {raw_status}",
                    _shape_of(result),
                    _http_status_error_class(raw_status),
                )
        payload = result.get("data")
        if not isinstance(payload, dict):
            return (
                False,
                http_status,
                f"response data is not an object (got {type(payload).__name__})",
                _shape_of(result),
                "INVALID_RESPONSE",
            )

    if not payload:
        return (
            False,
            http_status,
            "response payload is empty",
            _shape_of(result),
            "EMPTY_RESPONSE",
        )
    if expected_keys:
        missing = [key for key in expected_keys if key not in payload]
        if missing:
            return (
                False,
                http_status,
                f"response is missing expected key(s): {', '.join(missing)}",
                _shape_of(result),
                "RESPONSE_SHAPE",
            )
    return True, http_status, None, _shape_of(result), "NONE"


async def _execute_plan(
    plan: PlannedCheck,
    *,
    executor: ProbeExecutor,
    timeout: float,
    timestamp: str,
) -> dict[str, Any]:
    probe = plan.probe
    if plan.skip_reason:
        return _evidence(
            plan,
            status="SKIPPED",
            timestamp=timestamp,
            latency_ms=None,
            http_status=None,
            response_shape=None,
            error_class="SKIPPED",
            reason=plan.skip_reason,
        )

    started = time.perf_counter()
    try:
        call = _dispatch_probe(plan, executor, timeout)
        result = await asyncio.wait_for(call, timeout=timeout)
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)

        if probe.mode == "test_connection":
            if not isinstance(result, dict):
                raise ValueError(
                    f"connector test_connection returned {type(result).__name__}, expected object"
                )
            if "ok" not in result:
                raise ValueError("connector test_connection returned no 'ok' flag")
            if result.get("ok") is not True:
                raw_reason = result.get("message") or "connector test_connection returned ok=false"
                reason = sanitize_error_message(raw_reason)
                raw_class = result.get("error_class")
                exc_class = classify_failure_reason(
                    reason, sanitize_error_message(raw_class) if raw_class else ""
                )
                if exc_class in {"NOT_CONFIGURED", "CONFIG_ERROR"}:
                    return _evidence(
                        plan,
                        status="SKIPPED",
                        timestamp=timestamp,
                        latency_ms=latency_ms,
                        http_status=None,
                        response_shape=_shape_of(result),
                        error_class=exc_class,
                        reason=f"could not certify: {reason}",
                    )
                return _evidence(
                    plan,
                    status="FAIL",
                    timestamp=timestamp,
                    latency_ms=latency_ms,
                    http_status=None,
                    response_shape=_shape_of(result),
                    error_class=exc_class,
                    reason=reason,
                )
            return _evidence(
                plan,
                status="PASS",
                timestamp=timestamp,
                latency_ms=latency_ms,
                http_status=None,
                response_shape=_shape_of(result),
                error_class="NONE",
                reason=None,
            )

        if probe.mode == "health_check":
            if not isinstance(result, dict) or result.get("ok") is not True:
                raw_reason = (
                    result.get("message") if isinstance(result, dict) else str(result)
                ) or "health check did not report ok=true"
                reason = sanitize_error_message(raw_reason)
                exc_class = classify_failure_reason(reason)
                if exc_class in {"NOT_CONFIGURED", "CONFIG_ERROR"}:
                    return _evidence(
                        plan,
                        status="SKIPPED",
                        timestamp=timestamp,
                        latency_ms=latency_ms,
                        http_status=None,
                        response_shape=_shape_of(result),
                        error_class=exc_class,
                        reason=f"could not certify: {reason}",
                    )
                return _evidence(
                    plan,
                    status="FAIL",
                    timestamp=timestamp,
                    latency_ms=latency_ms,
                    http_status=None,
                    response_shape=_shape_of(result),
                    error_class=exc_class,
                    reason=reason,
                )
            return _evidence(
                plan,
                status="PASS",
                timestamp=timestamp,
                latency_ms=latency_ms,
                http_status=None,
                response_shape=_shape_of(result),
                error_class="NONE",
                reason=None,
            )

        ok, http_status, reason, shape, error_class = _validate_operation_result(
            result, probe.expected_keys
        )
        if ok:
            return _evidence(
                plan,
                status="PASS",
                timestamp=timestamp,
                latency_ms=latency_ms,
                http_status=http_status,
                response_shape=shape,
                error_class="NONE",
                reason=None,
            )
        return _evidence(
            plan,
            status="FAIL",
            timestamp=timestamp,
            latency_ms=latency_ms,
            http_status=http_status,
            response_shape=shape,
            error_class=error_class,
            reason=reason or "invalid response",
        )
    except asyncio.TimeoutError:
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        return _evidence(
            plan,
            status="FAIL",
            timestamp=timestamp,
            latency_ms=latency_ms,
            http_status=None,
            response_shape=None,
            error_class="TIMEOUT",
            reason=f"probe exceeded the {timeout:g}s harness timeout",
        )
    except Exception as exc:  # noqa: BLE001 - evidence is the deliverable
        latency_ms = round((time.perf_counter() - started) * 1000.0, 2)
        exc_class = _error_class(exc)
        reason = sanitize_error_message(exc)
        classified = classify_failure_reason(reason, exc_class)
        if classified in {"NOT_CONFIGURED", "CONFIG_ERROR"}:
            return _evidence(
                plan,
                status="SKIPPED",
                timestamp=timestamp,
                latency_ms=latency_ms,
                http_status=None,
                response_shape=None,
                error_class=classified,
                reason=f"could not certify: {reason}",
            )
        return _evidence(
            plan,
            status="FAIL",
            timestamp=timestamp,
            latency_ms=latency_ms,
            http_status=None,
            response_shape=None,
            error_class=classified,
            reason=reason,
        )


def _dispatch_probe(plan: PlannedCheck, executor: ProbeExecutor, timeout: float) -> Any:
    probe = plan.probe
    if probe.mode == "test_connection":
        return executor.test_connection(probe.connector_key, plan.credentials, timeout)
    if probe.mode == "health_check":
        return executor.health_check(probe.connector_key, plan.credentials, timeout)
    return executor.execute_operation(
        probe.connector_key,
        probe.operation,
        probe.params,
        plan.credentials,
        timeout,
    )


def _evidence(
    plan: PlannedCheck,
    *,
    status: str,
    timestamp: str,
    latency_ms: float | None,
    http_status: int | None,
    response_shape: Any,
    error_class: str,
    reason: str | None,
) -> dict[str, Any]:
    evidence = {
        "connector_key": plan.connector_key,
        "display_name": plan.meta.display_name,
        "implementation_kind": plan.meta.implementation_kind,
        "auth_requirement": plan.meta.auth_requirement,
        "operations_tested": [plan.probe.operation],
        "request_target": plan.target_host,
        "status": status,
        "latency_ms": latency_ms,
        "http_status": http_status,
        "response_shape": response_shape,
        "error_class": error_class,
        "reason": reason,
        "timestamp": timestamp,
    }
    return redact_value(evidence)


def summarize_evidence(evidence: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    counts = {"PASS": 0, "FAIL": 0, "SKIPPED": 0}
    for item in evidence:
        status = str(item.get("status", "")).upper()
        if status in counts:
            counts[status] += 1
    return {
        "total": len(evidence),
        "pass": counts["PASS"],
        "fail": counts["FAIL"],
        "skipped": counts["SKIPPED"],
    }


def build_report(
    evidence: Sequence[Mapping[str, Any]],
    *,
    timeout: float,
    selection: Sequence[str],
    generated_at: str | None = None,
) -> dict[str, Any]:
    generated_at = generated_at or datetime.now(timezone.utc).isoformat()
    summary = summarize_evidence(evidence)
    return redact_value(
        {
            "schema_version": SCHEMA_VERSION,
            "harness": "live_connector_certification",
            "harness_version": HARNESS_VERSION,
            "generated_at": generated_at,
            "mode": "live",
            "timeout_seconds": timeout,
            "selection": list(selection),
            "summary": summary,
            "connectors": list(evidence),
            "notes": [
                "A PASS requires a real network request and a validated response shape.",
                "Missing credentials are SKIPPED, never PASS.",
                "Contract tests and mocked connector tests are not live certification.",
                "Request targets are recorded as hosts only; credentials and URLs with "
                "query secrets are never written to evidence.",
            ],
        }
    )


async def certify(
    probes: Sequence[ProbeSpec],
    *,
    config: Mapping[str, Any] | None = None,
    timeout: float = 20.0,
    executor: ProbeExecutor | None = None,
    metadata: Mapping[str, ConnectorMeta] | None = None,
    generated_at: str | None = None,
) -> dict[str, Any]:
    """Run live probes and return a redacted evidence report."""
    plans = build_planned_checks(probes, config=config, metadata=metadata)
    executor = executor or RegistryProbeExecutor()
    timestamp = generated_at or datetime.now(timezone.utc).isoformat()
    evidence: list[dict[str, Any]] = []
    for plan in plans:
        evidence.append(
            await _execute_plan(
                plan, executor=executor, timeout=timeout, timestamp=timestamp
            )
        )
    return build_report(
        evidence,
        timeout=timeout,
        selection=[p.connector_key for p in probes],
        generated_at=timestamp,
    )


# ---------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------


def _md_cell(value: Any, *, max_len: int = 160) -> str:
    text = "" if value is None else redact_text(value)
    text = text.replace("|", "\\|").replace("\n", " ").replace("\r", " ")
    if len(text) > max_len:
        text = text[: max_len - 3] + "..."
    return text


def _fmt_latency(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value:.0f} ms"
    return "-"


def render_markdown(report: Mapping[str, Any]) -> str:
    summary = report.get("summary", {})
    evidence = list(report.get("connectors", []))
    generated_at = str(report.get("generated_at", ""))
    timeout = report.get("timeout_seconds", "-")
    lines: list[str] = [
        "# Live Connector Certification",
        "",
        f"- **Generated:** {_md_cell(generated_at)}",
        f"- **Harness:** `{HARNESS_VERSION}`",
        "- **Mode:** live network probes only",
        f"- **Per-probe timeout:** {_md_cell(timeout)}s",
        f"- **Report schema:** `{SCHEMA_VERSION}`",
        "",
        "> **Contract and mock test suites are not live certification.** "
        "A PASS below requires a real request to the provider and a validated "
        "response shape. Missing credentials are SKIPPED, never PASS. Network "
        "and provider failures are FAIL (or SKIPPED when the connector reports "
        "missing configuration/dependencies) with a sanitized reason.",
        "",
        "## Summary",
        "",
        "| PASS | FAIL | SKIPPED | TOTAL |",
        "|---:|---:|---:|---:|",
        (
            f"| {int(summary.get('pass', 0))} | {int(summary.get('fail', 0))} | "
            f"{int(summary.get('skipped', 0))} | {int(summary.get('total', 0))} |"
        ),
        "",
    ]

    failures = [item for item in evidence if item.get("status") == "FAIL"]
    if failures:
        lines.extend(["### Failures", ""])
        for item in failures:
            lines.append(
                f"- **{_md_cell(item.get('connector_key'))}** "
                f"(`{_md_cell(item.get('error_class'))}`): "
                f"{_md_cell(item.get('reason'))}"
            )
        lines.append("")

    skipped = [item for item in evidence if item.get("status") == "SKIPPED"]
    if skipped:
        lines.extend(["### Skips", ""])
        for item in skipped:
            lines.append(
                f"- **{_md_cell(item.get('connector_key'))}**: "
                f"{_md_cell(item.get('reason'))}"
            )
        lines.append("")

    lines.extend(["## Results by implementation kind", ""])
    grouped: dict[str, list[Mapping[str, Any]]] = {}
    for item in evidence:
        kind = str(item.get("implementation_kind") or "unknown")
        grouped.setdefault(kind, []).append(item)

    for kind in sorted(grouped):
        items = sorted(grouped[kind], key=lambda row: str(row.get("connector_key")))
        pass_count = sum(1 for row in items if row.get("status") == "PASS")
        fail_count = sum(1 for row in items if row.get("status") == "FAIL")
        skip_count = sum(1 for row in items if row.get("status") == "SKIPPED")
        lines.extend(
            [
                f"### {_md_cell(kind)} ({len(items)})",
                "",
                f"PASS: {pass_count} | FAIL: {fail_count} | SKIPPED: {skip_count}",
                "",
                "| Connector | Operation | Target host | Auth requirement | Status | "
                "Latency | HTTP | Response shape | Error class | Reason |",
                "|---|---|---|---|---|---:|---:|---|---|---|",
            ]
        )
        for item in items:
            shape = item.get("response_shape")
            if isinstance(shape, (dict, list)):
                shape_text = json.dumps(shape, sort_keys=True, separators=(",", ":"))
            else:
                shape_text = "" if shape is None else str(shape)
            operations = item.get("operations_tested") or []
            operations_text = (
                ", ".join(str(op) for op in operations)
                if isinstance(operations, list)
                else str(operations)
            )
            lines.append(
                "| "
                + " | ".join(
                    [
                        f"`{_md_cell(item.get('connector_key'))}`",
                        f"`{_md_cell(operations_text)}`",
                        f"`{_md_cell(item.get('request_target'))}`",
                        _md_cell(item.get("auth_requirement")),
                        f"**{_md_cell(item.get('status'))}**",
                        _fmt_latency(item.get("latency_ms")),
                        _md_cell(item.get("http_status")),
                        f"`{_md_cell(shape_text, max_len=120)}`",
                        f"`{_md_cell(item.get('error_class'))}`",
                        _md_cell(item.get("reason")),
                    ]
                )
                + " |"
            )
        lines.append("")

    lines.extend(
        [
            "## Run",
            "",
            "From the repository root:",
            "",
            "```powershell",
            r".venv\Scripts\python.exe backend\scripts\live_connector_certification.py --all-public",
            r".venv\Scripts\python.exe backend\scripts\live_connector_certification.py --connector github --config cert.json",
            r".venv\Scripts\python.exe backend\scripts\live_connector_certification.py --all-public --dry-run",
            "```",
            "",
            "Options: `--connector KEY` (repeatable), `--all-public`, `--config PATH` "
            "(JSON/YAML), `--report PATH`, `--markdown PATH`, `--timeout SECONDS`, "
            "`--dry-run`.",
            "",
            "Credentials file (values may use `${ENV_VAR}` placeholders):",
            "",
            "```json",
            "{",
            '  "connectors": {',
            '    "github": {"credentials": {"access_token": "${GITHUB_TOKEN}"}}',
            "  }",
            "}",
            "```",
            "",
            "## Scope",
            "",
            "- Public probes use the connectors' fixed read-only operations against "
            "their documented public endpoints.",
            "- Enterprise probes are config-driven and read-only: connector "
            "`test_connection` calls, AWS IAM `list_users`, or S3 `ListBuckets`.",
            "- Enterprise keys: "
            + ", ".join(f"`{key}`" for key in ENTERPRISE_PROBES)
            + ".",
            "- No credential value, Authorization header, cookie, password, or URL "
            "with a query string is written to this report.",
            "- A SKIPPED result means the probe did not run; it is not evidence of "
            "provider behavior.",
            "",
        ]
    )
    # Every dynamic cell was passed through _md_cell (which redacts). Do not
    # run the text redactor over the whole document: it would rewrite the
    # static JSON credential example into invalid JSON.
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def _selection_from_args(args: argparse.Namespace) -> list[ProbeSpec]:
    requested: list[str] = []
    if args.all_public:
        requested.extend(PUBLIC_SUITE)
    for raw in args.connector or []:
        key = str(raw).strip().lower()
        if key in {"all-public", "public"}:
            requested.extend(PUBLIC_SUITE)
        elif key == "all":
            requested.extend(ALL_PROBES.keys())
        else:
            requested.append(key)
    if not requested:
        requested.extend(PUBLIC_SUITE)

    deduped: list[str] = []
    seen: set[str] = set()
    for key in requested:
        if key in seen:
            continue
        seen.add(key)
        deduped.append(key)

    unknown = [key for key in deduped if key not in ALL_PROBES]
    if unknown:
        raise ConfigError(
            "unknown connector(s): "
            + ", ".join(unknown)
            + ". Known keys: "
            + ", ".join(sorted(ALL_PROBES))
        )
    return [ALL_PROBES[key] for key in deduped]


def _print_dry_run(plans: Sequence[PlannedCheck]) -> None:
    print("Live connector certification - DRY RUN (no network requests)")
    print("=" * 108)
    print(
        f"{'Connector':<34} {'Kind':<14} {'Operation':<24} {'Target host':<36} "
        f"{'Credential state':<16} Action"
    )
    print("-" * 108)
    for plan in plans:
        action = "WOULD SKIP: " + redact_text(plan.skip_reason) if plan.skip_reason else "WOULD RUN"
        print(
            f"{plan.connector_key:<34} {plan.meta.implementation_kind:<14} "
            f"{plan.probe.operation:<24} {plan.target_host:<36} "
            f"{plan.credential_status:<16} {action}"
        )
    print("-" * 108)
    would_run = sum(1 for p in plans if not p.skip_reason)
    print(
        f"Planned checks: {len(plans)} | would run: {would_run} | "
        f"would skip: {len(plans) - would_run}"
    )
    print("No report was written in dry-run mode.")


def _print_summary(report: Mapping[str, Any], json_path: Path, md_path: Path) -> None:
    summary = report.get("summary", {})
    print(
        f"Live connector certification: PASS={summary.get('pass', 0)} "
        f"FAIL={summary.get('fail', 0)} SKIPPED={summary.get('skipped', 0)} "
        f"TOTAL={summary.get('total', 0)}"
    )
    for item in report.get("connectors", []):
        line = (
            f"  {str(item.get('status', '')):<8} {item.get('connector_key', ''):<34} "
            f"{item.get('operations_tested', [''])[0] if item.get('operations_tested') else '':<24} "
            f"{item.get('request_target', '')}"
        )
        if item.get("status") == "FAIL":
            line += f" | {item.get('error_class')}: {item.get('reason')}"
        elif item.get("status") == "SKIPPED":
            line += f" | {item.get('reason')}"
        print(line)
    print(f"JSON evidence: {json_path}")
    print(f"Markdown evidence: {md_path}")


def write_reports(report: Mapping[str, Any], json_path: Path, md_path: Path) -> None:
    """Write redacted JSON and Markdown evidence atomically enough for CI."""
    safe_report = redact_value(report)
    json_path.parent.mkdir(parents=True, exist_ok=True)
    md_path.parent.mkdir(parents=True, exist_ok=True)
    # The structured report is already redacted value-by-value. Do not run a
    # text redactor over serialized JSON: it can turn a redacted key/value
    # pair into an invalid JSON string. Markdown is text and is redacted.
    json_text = json.dumps(safe_report, indent=2, ensure_ascii=False, sort_keys=False)
    md_text = render_markdown(safe_report)
    json_path.write_text(json_text + "\n", encoding="utf-8", newline="\n")
    md_path.write_text(md_text + "\n", encoding="utf-8", newline="\n")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Run truthful, read-only live certification probes and publish evidence. "
            "Contract/mock tests are not live certification."
        )
    )
    parser.add_argument(
        "--connector",
        action="append",
        metavar="KEY",
        help=(
            "Connector key to probe (repeatable). Use 'all-public' or 'all' to "
            "expand a suite. Defaults to the public suite."
        ),
    )
    parser.add_argument(
        "--all-public",
        action="store_true",
        help="Probe every connector in the public, credential-free suite.",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="Optional JSON/YAML credentials file (env placeholders supported).",
    )
    parser.add_argument(
        "--report",
        metavar="PATH",
        default=str(DEFAULT_REPORT),
        help=f"JSON evidence path (default: {DEFAULT_REPORT}).",
    )
    parser.add_argument(
        "--markdown",
        metavar="PATH",
        default=str(DEFAULT_MARKDOWN),
        help=f"Markdown evidence path (default: {DEFAULT_MARKDOWN}).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=20.0,
        metavar="SECONDS",
        help="Per-probe timeout in seconds (default: 20).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List planned checks without making network requests or writing reports.",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.timeout <= 0:
        print("error: --timeout must be greater than zero", file=sys.stderr)
        return 2
    try:
        probes = _selection_from_args(args)
        config = load_config(args.config)
        metadata = load_connector_metadata([p.connector_key for p in probes])
        plans = build_planned_checks(probes, config=config, metadata=metadata)
    except ConfigError as exc:
        print(f"error: {redact_text(exc)}", file=sys.stderr)
        return 2
    except KeyError as exc:
        print(f"error: {redact_text(exc)}", file=sys.stderr)
        return 2

    if args.dry_run:
        _print_dry_run(plans)
        return 0

    report = asyncio.run(
        certify(
            probes,
            config=config,
            timeout=args.timeout,
            metadata=metadata,
        )
    )
    json_path = Path(args.report)
    md_path = Path(args.markdown)
    write_reports(report, json_path, md_path)
    _print_summary(report, json_path, md_path)
    return 1 if int(report.get("summary", {}).get("fail", 0)) else 0


if __name__ == "__main__":
    raise SystemExit(main())
