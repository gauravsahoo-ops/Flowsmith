"""Native SQL connectors over the PostgreSQL wire protocol.

CrateDB and QuestDB expose the PostgreSQL wire protocol. This module reaches
them with the installed ``psycopg`` 3 driver through the existing
:class:`~app.providers.postgres.PostgresProviderClient` (SQLAlchemy Core with
the ``postgresql+psycopg`` dialect). There is no HTTP/REST branch: the only
network transport is a TCP connection to the credential's host and port.

TimescaleDB is deliberately **not** defined here. It is a PostgreSQL extension
and is already served by the existing ``postgres`` connector through the
catalog-parity ``timescale_db -> postgres`` alias; adding a second connector
would duplicate that key and connection path.

Credential mapping
------------------
Both connectors accept the same credential shape::

    host, port, database, user, password, sslmode

``host``/``port``/``database``/``user``/``password``/``sslmode`` are assembled
into a single SQLAlchemy URL. The URL is handed to the existing Postgres
provider as its ``dsn`` credential, so connection pooling, thread off-loading,
parameter binding, and SQLAlchemy error typing stay in one place. An
``endpoint_url`` field is never read; the host always comes from the
credential itself.

``connector_id`` values intentionally match the catalog keys (``crate_db``,
``quest_db``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from pydantic import AliasChoices, BaseModel, Field
from sqlalchemy.engine import URL

from app.connectors import (
    ConnectorCategory,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorHealthCheck,
    ConnectorSDK,
    ConnectorStatus,
    make_connector_error,
)
from app.providers.postgres import PostgresProviderClient

# libpq-supported SSL modes. Keeping the set closed prevents a credential
# from smuggling arbitrary driver options into the connection URL.
_ALLOWED_SSLMODES = frozenset(
    {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}
)
_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_$]*$")


@dataclass(frozen=True)
class PostgresWireVendor:
    """Static metadata and connection defaults for one wire-compatible DB."""

    key: str
    display_name: str
    product_name: str
    description: str
    default_port: int
    default_sslmode: str
    # How catalog operations are implemented:
    #   "information_schema" - CrateDB information_schema query
    #   "questdb_functions" - QuestDB tables()/table_columns() query
    catalog_kind: str


CRATE_DB_SPEC = PostgresWireVendor(
    key="crate_db",
    display_name="CrateDB",
    product_name="CrateDB",
    description=(
        "Run parameterised SQL against CrateDB over the PostgreSQL wire "
        "protocol (psycopg 3)."
    ),
    default_port=5432,
    default_sslmode="prefer",
    catalog_kind="information_schema",
)
QUEST_DB_SPEC = PostgresWireVendor(
    key="quest_db",
    display_name="QuestDB",
    product_name="QuestDB",
    description=(
        "Run parameterised SQL against QuestDB over the PostgreSQL wire "
        "protocol (psycopg 3)."
    ),
    default_port=8812,
    default_sslmode="disable",
    catalog_kind="questdb_functions",
)

NATIVE_SQL_SPECS: dict[str, PostgresWireVendor] = {
    spec.key: spec for spec in (CRATE_DB_SPEC, QUEST_DB_SPEC)
}
# Alias used by callers that prefer a more explicit name.
SQL_VENDOR_SPECS = NATIVE_SQL_SPECS

_CRATE_LIST_TABLES_SQL = (
    "SELECT table_schema, table_name FROM information_schema.tables "
    "WHERE table_type = 'BASE TABLE' "
    "AND table_schema NOT IN ('sys', 'information_schema', 'pg_catalog') "
    "ORDER BY table_schema, table_name"
)
_CRATE_DESCRIBE_SQL = (
    "SELECT column_name, data_type, is_nullable, column_default "
    "FROM information_schema.columns "
    "WHERE table_name = :table AND table_schema = :schema "
    "ORDER BY ordinal_position"
)
_QUEST_LIST_TABLES_SQL = "SELECT name AS table_name FROM tables() ORDER BY name"
# table_columns() requires a quoted literal, not a bind parameter. The table
# name is validated as a plain SQL identifier before this template is used.
_QUEST_DESCRIBE_SQL = (
    'SELECT "column" AS column_name, "type" AS data_type, indexed, designated '
    "FROM table_columns('{table}')"
)

_OPERATION_ALIASES = {
    "query": "query",
    "execute_query": "query",
    "executequery": "query",
    "execute": "execute",
    "list": "list_tables",
    "list_tables": "list_tables",
    "listtables": "list_tables",
    "describe": "describe_table",
    "describe_table": "describe_table",
    "describetable": "describe_table",
}

_AUTH_MARKERS = (
    "password authentication failed",
    "authentication failed",
    "invalid password",
    "invalid authorization",
    "28000",
    "28p01",
)
_TIMEOUT_MARKERS = ("timeout", "timed out", "time limit")
_CONNECTION_MARKERS = (
    "connection refused",
    "connection reset",
    "could not connect",
    "could not translate host",
    "server closed the connection",
    "terminating connection",
    "no route to host",
    "network is unreachable",
    "ssl connection has been closed",
)
_NOT_FOUND_MARKERS = ("does not exist", "undefined table", "no such table")


class PostgresWireConnectorParams(BaseModel):
    operation: str = Field(
        default="query",
        description="query | execute | list_tables | describe_table.",
    )
    sql: str = Field(default="", description="SQL statement (query/execute).")
    params: dict[str, Any] = Field(default_factory=dict, description="Named bind parameters.")
    table: str = Field(default="", description="Target table (describe_table).")
    schema_name: str = Field(
        default="",
        validation_alias=AliasChoices("schema_name", "schema"),
        description="Optional schema (describe_table).",
    )
    max_rows: int = Field(default=1000, ge=1, le=10000, description="Row cap for query.")


def _clean_required(raw: dict[str, Any], field: str, product: str) -> str:
    value = str((raw or {}).get(field) or "").strip()
    if not value:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            f"{product} credential is missing '{field}'. Configure "
            f"host, port, database, user, password, and sslmode before running this operation.",
            retryable=False,
        )
    return value


def _clean_host(raw: dict[str, Any], product: str) -> str:
    host = _clean_required(raw, "host", product)
    if "://" in host or any(char in host for char in ("/", "?", "#")):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential 'host' must be a plain hostname or IP address, not a URL.",
            retryable=False,
        )
    return host


def _clean_port(raw: dict[str, Any], default: int, product: str) -> int:
    value = (raw or {}).get("port")
    if value is None or str(value).strip() == "":
        return default
    try:
        port = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential 'port' must be an integer between 1 and 65535.",
            retryable=False,
        ) from exc
    if not 1 <= port <= 65535:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential 'port' must be between 1 and 65535.",
            retryable=False,
        )
    return port


def _clean_sslmode(raw: dict[str, Any], default: str, product: str) -> str:
    value = str((raw or {}).get("sslmode") or default).strip().lower()
    if value not in _ALLOWED_SSLMODES:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential 'sslmode' must be one of: "
            f"{', '.join(sorted(_ALLOWED_SSLMODES))}.",
            retryable=False,
        )
    return value


def _normalise_sql_credentials(raw: dict[str, Any], spec: PostgresWireVendor) -> dict[str, Any]:
    """Map credential fields onto the Postgres provider's DSN contract.

    The existing provider owns DSN scheme validation and SQLAlchemy engine
    creation. Building the DSN here (rather than duplicating a psycopg
    connection) means these connectors only add vendor metadata and catalog
    query differences.
    """
    if not isinstance(raw, dict):
        raw = {}
    host = _clean_host(raw, spec.product_name)
    port = _clean_port(raw, spec.default_port, spec.product_name)
    database = _clean_required(raw, "database", spec.product_name)
    user = _clean_required(raw, "user", spec.product_name)
    password = _clean_required(raw, "password", spec.product_name)
    sslmode = _clean_sslmode(raw, spec.default_sslmode, spec.product_name)

    # The provider allows only postgresql://, postgresql+psycopg2://,
    # postgresql+psycopg://, and postgres:// prefixes. psycopg 3 is the
    # installed driver, so pin that explicitly.
    url = URL.create(
        "postgresql+psycopg",
        username=user,
        password=password,
        host=host,
        port=port,
        database=database,
        query={"sslmode": sslmode},
    )
    return {
        "dsn": url.render_as_string(hide_password=False),
        "host": host,
        "port": port,
        "database": database,
        "user": user,
        "sslmode": sslmode,
    }


def _translate_provider_error(exc: ConnectorError, spec: PostgresWireVendor) -> ConnectorError:
    """Refine the generic SQL provider taxonomy where the message is unambiguous."""
    message = str(exc)
    lowered = message.lower()
    code = exc.code
    retryable = exc.retryable

    if any(marker in lowered for marker in _AUTH_MARKERS):
        code = ConnectorErrorCode.AUTH_FAILED.value
        retryable = False
    elif any(marker in lowered for marker in _TIMEOUT_MARKERS):
        code = ConnectorErrorCode.TIMEOUT.value
        retryable = True
    elif any(marker in lowered for marker in _CONNECTION_MARKERS):
        code = ConnectorErrorCode.UNAVAILABLE.value
        retryable = True
    elif any(marker in lowered for marker in _NOT_FOUND_MARKERS):
        code = ConnectorErrorCode.NOT_FOUND.value
        retryable = False

    if code == exc.code and retryable == exc.retryable:
        return exc
    return make_connector_error(
        ConnectorErrorCode(code),
        f"{spec.product_name} operation failed: {message}",
        retryable=retryable,
    )


def _require_rows(result: Any, spec: PostgresWireVendor, action: str) -> list[dict[str, Any]]:
    """Reject malformed provider output instead of treating it as an empty success."""
    if not isinstance(result, dict) or not isinstance(result.get("rows"), list):
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{spec.product_name} {action} did not return a row set from the database.",
            retryable=False,
        )
    rows = result["rows"]
    if not all(isinstance(row, dict) for row in rows):
        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{spec.product_name} {action} returned rows in an unexpected shape.",
            retryable=False,
        )
    return rows


def _validate_identifier(value: str, label: str, spec: PostgresWireVendor) -> str:
    text = (value or "").strip()
    if not _IDENTIFIER_RE.fullmatch(text):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{spec.product_name} {label} must be a plain identifier "
            "(letters, digits, underscore; must not start with a digit).",
            retryable=False,
        )
    return text


def _nullable(value: Any) -> bool | None:
    if isinstance(value, bool):
        return value
    if value is None:
        return None
    return str(value).strip().lower() in ("yes", "true", "t", "1")


class PostgresWireSQLConnector(ConnectorSDK):
    """Base connector for PostgreSQL-wire databases (not PostgreSQL itself)."""

    vendor: PostgresWireVendor
    category = ConnectorCategory.API
    version = "1.0.0"

    def __init__(self) -> None:
        spec = self.vendor
        super().__init__(spec.key, spec.display_name, spec.description)
        self._provider = PostgresProviderClient()
        self.credentials: dict[str, Any] = {}

    @property
    def node_types(self) -> list[str]:
        return [self.vendor.key]

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------

    async def connect(self, config: dict[str, Any]) -> bool:
        self.credentials = config or {}
        try:
            _normalise_sql_credentials(self.credentials, self.vendor)
        except ConnectorError:
            self.status = ConnectorStatus.ERROR
            return False
        self.status = ConnectorStatus.CONNECTED
        return True

    async def disconnect(self) -> None:
        self.credentials = {}
        self.status = ConnectorStatus.DISCONNECTED
        self._metadata.clear()

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        import time

        start = time.perf_counter()
        try:
            normalised = _normalise_sql_credentials(creds or {}, self.vendor)
            result = await self._provider.query(
                {"dsn": normalised["dsn"]}, "SELECT 1 AS ping", None, max_rows=1
            )
            rows = _require_rows(result, self.vendor, "connection test")
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            if rows:
                return {
                    "ok": True,
                    "message": f"Successfully connected to {self.vendor.product_name} (SELECT 1 OK).",
                    "latency_ms": elapsed,
                }
            return {
                "ok": False,
                "message": f"{self.vendor.product_name} returned no rows for SELECT 1.",
                "latency_ms": elapsed,
            }
        except Exception as exc:
            return {
                "ok": False,
                "message": f"{self.vendor.product_name} connection test failed: {exc}",
            }

    async def op_health_check(self) -> ConnectorHealthCheck:
        try:
            normalised = _normalise_sql_credentials(self.credentials or {}, self.vendor)
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))
        try:
            result = await self._provider.query(
                {"dsn": normalised["dsn"]}, "SELECT 1 AS ping", None, max_rows=1
            )
            rows = _require_rows(result, self.vendor, "health check")
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))
        if not rows:
            return ConnectorHealthCheck(
                healthy=False,
                message=f"{self.vendor.product_name} health check returned no rows.",
            )
        return ConnectorHealthCheck(
            healthy=True,
            message=f"{self.vendor.product_name} accepted SELECT 1 over the PostgreSQL wire protocol.",
        )

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = payload or {}
        try:
            params = PostgresWireConnectorParams.model_validate(raw_payload)
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                f"Invalid {self.vendor.display_name} payload: {exc}",
                retryable=False,
            ) from exc

        requested = (operation or "").strip().lower()
        payload_operation = str(raw_payload.get("operation") or "").strip().lower()
        if requested in ("", "execute") and payload_operation:
            requested = payload_operation
        op = _OPERATION_ALIASES.get(requested or "query")
        if op is None:
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported {self.vendor.display_name} operation '{operation}'.",
                retryable=False,
            )

        credential_bag = ((context or {}).get("credentials") or {})
        raw_creds = credential_bag.get(self.vendor.key) or {}
        normalised = _normalise_sql_credentials(raw_creds, self.vendor)
        provider_creds = {"dsn": normalised["dsn"]}

        if op in ("query", "execute"):
            statement = params.sql.strip()
            if not statement:
                raise make_connector_error(
                    ConnectorErrorCode.BAD_REQUEST,
                    f"{self.vendor.display_name} operation '{op}' requires 'sql'.",
                    retryable=False,
                )
            bound = params.params or None
            if op == "query":
                return await self._invoke(
                    "query",
                    self._provider.query,
                    provider_creds,
                    statement,
                    bound,
                    max_rows=params.max_rows,
                )
            return await self._invoke(
                "execute",
                self._provider.execute,
                provider_creds,
                statement,
                bound,
            )

        if op == "list_tables":
            return await self._list_tables(provider_creds)

        if op == "describe_table":
            table = _validate_identifier(params.table, "table", self.vendor)
            schema_value = params.schema_name
            schema = (
                _validate_identifier(schema_value, "schema", self.vendor)
                if schema_value.strip()
                else ""
            )
            return await self._describe_table(provider_creds, table, schema or None)

        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            f"Unsupported {self.vendor.display_name} operation '{operation}'.",
            retryable=False,
        )

    # ------------------------------------------------------------------
    # catalog operations
    # ------------------------------------------------------------------

    async def _list_tables(self, provider_creds: dict[str, Any]) -> dict[str, Any]:
        spec = self.vendor
        if spec.catalog_kind == "information_schema":
            result = await self._invoke(
                "list_tables",
                self._provider.query,
                provider_creds,
                _CRATE_LIST_TABLES_SQL,
                None,
                max_rows=10000,
            )
            rows = _require_rows(result, spec, "list_tables")
            names = {
                str(row.get("table_name"))
                for row in rows
                if row.get("table_name") not in (None, "")
            }
            tables = sorted(names)
            return {"tables": tables, "count": len(tables)}

        if spec.catalog_kind == "questdb_functions":
            result = await self._invoke(
                "list_tables",
                self._provider.query,
                provider_creds,
                _QUEST_LIST_TABLES_SQL,
                None,
                max_rows=10000,
            )
            rows = _require_rows(result, spec, "list_tables")
            names = {
                str(row.get("table_name") or row.get("name"))
                for row in rows
                if (row.get("table_name") or row.get("name")) not in (None, "")
            }
            tables = sorted(names)
            return {"tables": tables, "count": len(tables)}

        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{spec.product_name} has no configured list_tables strategy.",
            retryable=False,
        )

    async def _describe_table(
        self,
        provider_creds: dict[str, Any],
        table: str,
        schema: str | None,
    ) -> dict[str, Any]:
        spec = self.vendor
        if spec.catalog_kind == "information_schema":
            schema_name = schema or "doc"
            result = await self._invoke(
                "describe_table",
                self._provider.query,
                provider_creds,
                _CRATE_DESCRIBE_SQL,
                {"table": table, "schema": schema_name},
                max_rows=10000,
            )
            rows = _require_rows(result, spec, "describe_table")
            if not rows:
                raise make_connector_error(
                    ConnectorErrorCode.NOT_FOUND,
                    f"{spec.product_name} table '{schema_name}.{table}' was not found.",
                    retryable=False,
                )
            columns = [
                {
                    "name": row.get("column_name"),
                    "type": str(row.get("data_type") or ""),
                    "nullable": _nullable(row.get("is_nullable")),
                    "default": row.get("column_default"),
                    "primary_key": False,
                }
                for row in rows
            ]
            return {
                "table": table,
                "schema": schema_name,
                "columns": columns,
                "primary_key": [],
                "foreign_keys": [],
                "indexes": [],
            }

        if spec.catalog_kind == "questdb_functions":
            sql = _QUEST_DESCRIBE_SQL.format(table=table)
            result = await self._invoke(
                "describe_table",
                self._provider.query,
                provider_creds,
                sql,
                None,
                max_rows=10000,
            )
            rows = _require_rows(result, spec, "describe_table")
            if not rows:
                raise make_connector_error(
                    ConnectorErrorCode.NOT_FOUND,
                    f"{spec.product_name} table '{table}' was not found.",
                    retryable=False,
                )
            columns = [
                {
                    "name": row.get("column_name") or row.get("column"),
                    "type": str(row.get("data_type") or row.get("type") or ""),
                    "nullable": None,
                    "default": None,
                    "primary_key": False,
                    "indexed": bool(row.get("indexed")),
                    "designated_timestamp": bool(row.get("designated")),
                }
                for row in rows
            ]
            return {
                "table": table,
                "schema": None,
                "columns": columns,
                "primary_key": [],
                "foreign_keys": [],
                "indexes": [],
            }

        raise make_connector_error(
            ConnectorErrorCode.PROVIDER_ERROR,
            f"{spec.product_name} has no configured describe_table strategy.",
            retryable=False,
        )

    # ------------------------------------------------------------------
    # provider invocation
    # ------------------------------------------------------------------

    async def _invoke(self, action: str, func: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return await func(*args, **kwargs)
        except ConnectorError as exc:
            translated = _translate_provider_error(exc, self.vendor)
            if translated is exc:
                raise
            raise translated from exc
        except Exception as exc:
            raise make_connector_error(
                ConnectorErrorCode.PROVIDER_ERROR,
                f"{self.vendor.product_name} {action} failed ({type(exc).__name__}).",
                retryable=False,
            ) from exc


class CrateDBConnector(PostgresWireSQLConnector):
    vendor = CRATE_DB_SPEC


class QuestDBConnector(PostgresWireSQLConnector):
    vendor = QUEST_DB_SPEC


SQL_CONNECTOR_CLASSES = (CrateDBConnector, QuestDBConnector)

__all__ = [
    "CRATE_DB_SPEC",
    "QUEST_DB_SPEC",
    "NATIVE_SQL_SPECS",
    "SQL_VENDOR_SPECS",
    "PostgresWireVendor",
    "PostgresWireSQLConnector",
    "CrateDBConnector",
    "QuestDBConnector",
    "SQL_CONNECTOR_CLASSES",
]
