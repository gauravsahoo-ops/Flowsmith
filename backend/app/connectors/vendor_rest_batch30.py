"""Catalog conversion batch 30: native database and directory connectors.

This batch closes the database/wire-protocol portion of the remaining
catalog-only n8n nodes:

* ``crate_db``   - native CrateDB over the PostgreSQL wire protocol
* ``quest_db``   - native QuestDB over the PostgreSQL wire protocol
* ``ldap``       - native LDAP (ldap3), not HTTP
* ``microsoft_sql`` - an alias of the existing ``mssql`` connector

TimescaleDB is intentionally not implemented here: it is a PostgreSQL
extension and the catalog-parity workstream already maps ``timescale_db`` to
the existing native ``postgres`` connector. Adding another timescale connector
would duplicate that key and connection path.

The two SQL connectors live in :mod:`app.connectors.database_native` and share
the existing Postgres provider (psycopg 3 over SQLAlchemy). There is no
``endpoint_url`` and no HTTP fallback anywhere in this batch.

``microsoft_sql`` is deliberately **not** a new connector: the catalog key is
resolved to the existing ``mssql`` connector through
:data:`BATCH30_CONNECTOR_ALIASES` / :func:`resolve_batch30_connector_key`.
"""

from __future__ import annotations

import asyncio
import ssl
import time
from typing import Any

from ldap3 import (
    ALL_ATTRIBUTES,
    BASE,
    LEVEL,
    MODIFY_ADD,
    MODIFY_DELETE,
    MODIFY_REPLACE,
    NONE,
    SUBTREE,
    Connection,
    Server,
    Tls,
)
from ldap3.core.exceptions import LDAPException, LDAPInvalidCredentialsResult

from app.connectors import (
    ConnectorCategory,
    ConnectorDefinitionV1,
    ConnectorError,
    ConnectorErrorCode,
    ConnectorHealthCheck,
    ConnectorLifecycle,
    ConnectorOperationV1,
    ConnectorSDK,
    ConnectorStatus,
    CredentialTypeV1,
    make_connector_error,
)
from app.connectors.database_native import (
    CRATE_DB_SPEC,
    QUEST_DB_SPEC,
    CrateDBConnector,
    QuestDBConnector,
)

BATCH30_CATALOG_KEYS = frozenset({
    "crate_db",
    "ldap",
    "microsoft_sql",
    "quest_db",
})
BATCH30_SQL_CATALOG_KEYS = frozenset({"crate_db", "quest_db"})

MICROSOFT_SQL_CATALOG_KEY = "microsoft_sql"
MICROSOFT_SQL_CONNECTOR_KEY = "mssql"
# Also exported under a short name that reads well in orchestrator code.
MICROSOFT_SQL_ALIAS = MICROSOFT_SQL_CONNECTOR_KEY
BATCH30_CONNECTOR_ALIASES: dict[str, str] = {
    MICROSOFT_SQL_CATALOG_KEY: MICROSOFT_SQL_CONNECTOR_KEY,
}
# Alias name used by callers that expect the older *_KEYS spelling.
BATCH30_KEYS = BATCH30_CATALOG_KEYS

# Every catalog key in this batch is handled either natively or through an
# alias, so there is no "catalog-only" remainder here.
UNSUPPORTED_BATCH30_KEYS: dict[str, str] = {}

# Capabilities that are intentionally not exposed. Keeping them next to the
# implementation avoids implying support that the protocols do not have.
NATIVE_SQL_UNSUPPORTED_OPERATIONS: dict[str, str] = {
    "transaction": (
        "No explicit transaction operation is exposed. QuestDB has no general "
        "multi-statement transactions, so publishing a cross-vendor BEGIN/COMMIT "
        "contract would fail or silently degrade for one of the three databases."
    ),
    "insert_rows": (
        "Not part of batch 30's four-operation contract. Callers can use "
        "operation=execute with parameterised INSERT SQL."
    ),
}
LDAP_UNSUPPORTED_OPERATIONS: dict[str, str] = {
    "subtree_delete": (
        "Recursive subtree deletion is not exposed. ldap3's delete() removes one "
        "leaf entry; deleting a subtree would require enumerating every descendant "
        "and issuing destructive, non-atomic deletes. Use search + delete explicitly."
    ),
    "password_modify": (
        "RFC 3062 Password Modify extended operation is not exposed because "
        "password policy controls and hashing are server-specific; operation=update "
        "can modify ordinary directory attributes with the bound account's rights."
    ),
    "sasl_bind": (
        "Only simple and anonymous binds are supported. SASL/GSSAPI/EXTERNAL binds "
        "need a negotiated security layer and credentials this connector does not model."
    ),
    "paged_search": (
        "Simple paged results (RFC 2696) are not exposed; search returns at most "
        "the requested size_limit so a query cannot silently page forever."
    ),
}


# ---------------------------------------------------------------------------
# SQL definitions
# ---------------------------------------------------------------------------

_SQL_OPERATION_VERSION = "1.0.0"
_SQL_DEFINITION_VERSION = "1.0.0"


def _sql_operation(
    spec_key: str,
    key: str,
    display_name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    output_schema: dict[str, Any],
    *,
    retryable: bool,
    idempotency: str,
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key=spec_key,
        connector_version=_SQL_DEFINITION_VERSION,
        operation_key=key,
        operation_version=_SQL_OPERATION_VERSION,
        display_name=display_name,
        description=description,
        input_schema={
            "type": "object",
            "properties": properties,
            "required": required,
        },
        output_schema=output_schema,
        credential_require=spec_key,
        retryable=retryable,
        idempotency=idempotency,
        node_types=[spec_key],
    )


def _sql_operations(spec_key: str) -> dict[str, ConnectorOperationV1]:
    sql_prop = {
        "type": "string",
        "title": "SQL",
        "description": "SQL statement using :name bind parameters.",
    }
    params_prop = {
        "type": "object",
        "title": "Parameters",
        "description": 'Named bind values, e.g. {"status": "active"}.',
    }
    max_rows_prop = {
        "type": "integer",
        "title": "Max Rows",
        "default": 1000,
        "minimum": 1,
        "maximum": 10000,
        "description": "Row cap for query so a wide SELECT cannot exhaust memory.",
    }
    rows_out = {
        "type": "object",
        "properties": {
            "rows": {"type": "array", "items": {"type": "object"}},
            "count": {"type": "integer"},
            "truncated": {"type": "boolean"},
        },
    }
    describe_out = {
        "type": "object",
        "properties": {
            "table": {"type": "string"},
            "schema": {"type": ["string", "null"]},
            "columns": {"type": "array", "items": {"type": "object"}},
            "primary_key": {"type": "array", "items": {"type": "string"}},
            "foreign_keys": {"type": "array", "items": {"type": "object"}},
            "indexes": {"type": "array", "items": {"type": "object"}},
        },
    }
    return {
        "query": _sql_operation(
            spec_key,
            "query",
            "Query",
            "Run a SELECT and return rows capped at max_rows.",
            {"sql": sql_prop, "params": params_prop, "max_rows": max_rows_prop},
            ["sql"],
            rows_out,
            retryable=True,
            idempotency="idempotent",
        ),
        "execute": _sql_operation(
            spec_key,
            "execute",
            "Execute",
            "Run an INSERT/UPDATE/DELETE/DDL statement and report affected rows.",
            {"sql": sql_prop, "params": params_prop},
            ["sql"],
            {"type": "object", "properties": {"affected_rows": {"type": "integer"}}},
            retryable=True,
            idempotency="non_idempotent",
        ),
        "list_tables": _sql_operation(
            spec_key,
            "list_tables",
            "List Tables",
            "List tables visible to the credential.",
            {},
            [],
            {
                "type": "object",
                "properties": {
                    "tables": {"type": "array", "items": {"type": "string"}},
                    "count": {"type": "integer"},
                },
            },
            retryable=True,
            idempotency="idempotent",
        ),
        "describe_table": _sql_operation(
            spec_key,
            "describe_table",
            "Describe Table",
            "Inspect columns and available key/index metadata for a table.",
            {
                "table": {"type": "string", "title": "Table name"},
                "schema": {"type": "string", "title": "Schema (optional)"},
            },
            ["table"],
            describe_out,
            retryable=True,
            idempotency="idempotent",
        ),
    }


def _sql_credentials(spec) -> CredentialTypeV1:
    return CredentialTypeV1(
        type_key=spec.key,
        display_name=f"{spec.display_name} Credentials",
        description=(
            f"Host, port, database, user, password, and SSL mode for {spec.display_name}. "
            "The connector builds a PostgreSQL wire-protocol DSN; it never accepts an "
            "HTTP endpoint_url."
        ),
        secret_fields=["password"],
        validation_schema={
            "type": "object",
            "properties": {
                "host": {"type": "string", "title": "Host", "description": "Hostname or IP address."},
                "port": {
                    "type": "integer",
                    "title": "Port",
                    "default": spec.default_port,
                    "minimum": 1,
                    "maximum": 65535,
                },
                "database": {"type": "string", "title": "Database"},
                "user": {"type": "string", "title": "User"},
                "password": {"type": "string", "title": "Password", "format": "password"},
                "sslmode": {
                    "type": "string",
                    "title": "SSL Mode",
                    "default": spec.default_sslmode,
                    "enum": ["disable", "allow", "prefer", "require", "verify-ca", "verify-full"],
                },
            },
            "required": ["host", "database", "user", "password"],
        },
        encryption_required=True,
    )


def _build_sql_definition(spec) -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key=spec.key,
        display_name=spec.display_name,
        description=spec.description,
        category="database",
        connector_version=_SQL_DEFINITION_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=_sql_operations(spec.key),
        triggers={},
        credential_types={spec.key: _sql_credentials(spec)},
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_30",
            "protocol": "postgresql-wire",
            "driver": "psycopg (SQLAlchemy postgresql+psycopg, via PostgresProviderClient)",
            "catalog_strategy": spec.catalog_kind,
            "default_port": spec.default_port,
        },
        icon="database",
    )


def build_batch30_connectors() -> list[tuple[ConnectorSDK, ConnectorDefinitionV1]]:
    """Build the native CrateDB/QuestDB connectors and their definitions."""
    pairs: list[tuple[ConnectorSDK, ConnectorDefinitionV1]] = []
    for connector_cls, spec in (
        (CrateDBConnector, CRATE_DB_SPEC),
        (QuestDBConnector, QUEST_DB_SPEC),
    ):
        pairs.append((connector_cls(), _build_sql_definition(spec)))
    return pairs


# ---------------------------------------------------------------------------
# Microsoft SQL alias
# ---------------------------------------------------------------------------


def resolve_batch30_connector_key(connector_key: str) -> str:
    """Resolve a batch-30 catalog key to the connector that actually serves it.

    ``microsoft_sql`` resolves to the existing ``mssql`` connector. Other keys
    pass through unchanged.
    """
    return BATCH30_CONNECTOR_ALIASES.get((connector_key or "").strip(), connector_key)


def build_batch30_microsoft_sql_alias() -> tuple[ConnectorSDK, ConnectorDefinitionV1]:
    """Return the existing MSSQL connector/definition pair for ``microsoft_sql``.

    No second connector is constructed: callers register this instance under
    the resolved ``mssql`` key, and the catalog alias maps ``microsoft_sql`` to it.
    """
    from app.connectors.mssql_connector import MSSQLConnector
    from app.connectors.mssql_definition import build_mssql_definition

    return MSSQLConnector(), build_mssql_definition()


# ---------------------------------------------------------------------------
# LDAP
# ---------------------------------------------------------------------------

_LDAP_DEFINITION_VERSION = "1.0.0"
_LDAP_OPERATION_VERSION = "1.0.0"

_SCOPE_BY_NAME = {
    "base": BASE,
    "one": LEVEL,
    "onelevel": LEVEL,
    "one-level": LEVEL,
    "sub": SUBTREE,
    "subtree": SUBTREE,
}
_CHANGE_BY_NAME = {
    "add": MODIFY_ADD,
    "delete": MODIFY_DELETE,
    "remove": MODIFY_DELETE,
    "replace": MODIFY_REPLACE,
}

_LDAP_AUTH_RESULT_CODES = frozenset({48, 49})
_LDAP_FORBIDDEN_RESULT_CODES = frozenset({50, 53})
_LDAP_NOT_FOUND_RESULT_CODES = frozenset({32})
_LDAP_BAD_REQUEST_RESULT_CODES = frozenset({19, 21, 64, 65, 66, 67, 68, 69})
_LDAP_RETRYABLE_RESULT_CODES = frozenset({3, 4, 51, 52})

_LDAP_RESULT_CODES = {
    "LDAP_SUCCESS": 0,
    "LDAP_COMPARE_FALSE": 5,
    "LDAP_COMPARE_TRUE": 6,
    "LDAP_NO_SUCH_OBJECT": 32,
    "LDAP_INVALID_CREDENTIALS": 49,
}


def _as_bool(value: Any, default: bool = False) -> bool:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _as_float(value: Any, default: float, label: str, product: str) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential '{label}' must be a number.",
            retryable=False,
        ) from exc
    if number <= 0:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"{product} credential '{label}' must be greater than zero.",
            retryable=False,
        )
    return number


def _pick(payload: dict[str, Any], *names: str, default: Any = None) -> Any:
    for name in names:
        if name in payload:
            value = payload[name]
            if value is None:
                continue
            if isinstance(value, str) and not value.strip():
                continue
            return value
    return default


def _require_text(payload: dict[str, Any], names: tuple[str, ...], label: str) -> str:
    value = str(_pick(payload, *names, default="") or "").strip()
    if not value:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"LDAP operation requires '{label}'.",
            retryable=False,
        )
    return value


def _as_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return [str(value).strip()]


def _as_values(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [str(value)]


def _normalise_ldap_credentials(raw: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raw = {}
    host = str(_pick(raw, "host", "hostname", default="") or "").strip()
    if not host:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "LDAP credential is missing 'host'. Configure host, port, bind_dn, "
            "bind_password, and base_dn before running this operation.",
            retryable=False,
        )
    if "://" in host or any(char in host for char in ("/", "?", "#")):
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "LDAP credential 'host' must be a plain hostname or IP address; use "
            "the 'use_ssl' or 'start_tls' fields for transport security.",
            retryable=False,
        )

    use_ssl = _as_bool(_pick(raw, "use_ssl", "useSsl", "ldaps"), default=False)
    start_tls = _as_bool(_pick(raw, "start_tls", "startTls", "use_start_tls"), default=False)
    if use_ssl and start_tls:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "LDAP credential cannot enable both 'use_ssl' (LDAPS) and 'start_tls'.",
            retryable=False,
        )

    default_port = 636 if use_ssl else 389
    port_raw = _pick(raw, "port", default=None)
    if port_raw is None or str(port_raw).strip() == "":
        port = default_port
    else:
        try:
            port = int(str(port_raw).strip())
        except (TypeError, ValueError) as exc:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP credential 'port' must be an integer between 1 and 65535.",
                retryable=False,
            ) from exc
    if not 1 <= port <= 65535:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "LDAP credential 'port' must be between 1 and 65535.",
            retryable=False,
        )

    bind_dn = str(_pick(raw, "bind_dn", "bindDN", "bind_user", "username", "user", default="") or "").strip()
    bind_password = str(
        _pick(raw, "bind_password", "bindPassword", "password", default="") or ""
    )
    if bind_password and not bind_dn:
        raise make_connector_error(
            ConnectorErrorCode.NOT_CONFIGURED,
            "LDAP credential has a bind_password but no bind_dn.",
            retryable=False,
        )
    base_dn = str(_pick(raw, "base_dn", "baseDN", "base", default="") or "").strip()
    ca_cert_file = str(_pick(raw, "ca_cert_file", "caCertFile", "ca_certs_file", default="") or "").strip()
    return {
        "host": host,
        "port": port,
        "use_ssl": use_ssl,
        "start_tls": start_tls,
        "bind_dn": bind_dn,
        "bind_password": bind_password,
        "base_dn": base_dn,
        "tls_verify": _as_bool(_pick(raw, "tls_verify", "tlsVerify"), default=True),
        "ca_cert_file": ca_cert_file,
        "connect_timeout_seconds": _as_float(
            _pick(raw, "connect_timeout_seconds", "connectTimeoutSeconds"),
            10.0,
            "connect_timeout_seconds",
            "LDAP",
        ),
        "receive_timeout_seconds": _as_float(
            _pick(raw, "receive_timeout_seconds", "receiveTimeoutSeconds"),
            30.0,
            "receive_timeout_seconds",
            "LDAP",
        ),
    }


def _ldap_result(connection: Any) -> dict[str, Any]:
    result = getattr(connection, "result", None)
    return result if isinstance(result, dict) else {}


def _ldap_result_code(connection: Any) -> int | None:
    code = _ldap_result(connection).get("result")
    if code is None:
        return None
    try:
        return int(code)
    except (TypeError, ValueError):
        return None


def _ldap_failure(connection: Any, action: str) -> ConnectorError:
    result = _ldap_result(connection)
    code = _ldap_result_code(connection)
    description = str(result.get("description") or result.get("message") or "unknown LDAP error")
    detail = f" (result code {code}: {description})" if code is not None else f" ({description})"

    if code in _LDAP_AUTH_RESULT_CODES:
        error_code, retryable = ConnectorErrorCode.AUTH_FAILED, False
    elif code in _LDAP_FORBIDDEN_RESULT_CODES:
        error_code, retryable = ConnectorErrorCode.FORBIDDEN, False
    elif code in _LDAP_NOT_FOUND_RESULT_CODES:
        error_code, retryable = ConnectorErrorCode.NOT_FOUND, False
    elif code in _LDAP_BAD_REQUEST_RESULT_CODES:
        error_code, retryable = ConnectorErrorCode.BAD_REQUEST, False
    elif code in _LDAP_RETRYABLE_RESULT_CODES:
        error_code, retryable = ConnectorErrorCode.UNAVAILABLE, True
    else:
        error_code, retryable = ConnectorErrorCode.PROVIDER_ERROR, False
    return make_connector_error(
        error_code,
        f"LDAP {action} failed{detail}.",
        retryable=retryable,
    )


def _build_ldap_server(creds: dict[str, Any]) -> Server:
    tls = Tls(
        validate=ssl.CERT_REQUIRED if creds["tls_verify"] else ssl.CERT_NONE,
        ca_certs_file=creds["ca_cert_file"] or None,
    )
    return Server(
        creds["host"],
        port=creds["port"],
        use_ssl=creds["use_ssl"],
        tls=tls,
        get_info=NONE,
        connect_timeout=creds["connect_timeout_seconds"],
    )


def _open_ldap_connection(creds: dict[str, Any]) -> Connection:
    """Open, optionally StartTLS, and bind an LDAP connection.

    This is a real LDAP round-trip. A failed open or bind raises a typed
    ConnectorError; no caller receives an unbound connection.
    """
    server = _build_ldap_server(creds)
    connection = Connection(
        server,
        user=creds["bind_dn"] or None,
        password=creds["bind_password"] or None,
        auto_bind=False,
        receive_timeout=creds["receive_timeout_seconds"],
        raise_exceptions=False,
    )
    try:
        connection.open()
        if creds["start_tls"] and not creds["use_ssl"]:
            if not connection.start_tls():
                raise _ldap_failure(connection, "StartTLS negotiation")
        if not connection.bind():
            raise _ldap_failure(connection, "bind")
        return connection
    except ConnectorError:
        try:
            connection.unbind()
        except Exception:
            pass
        raise
    except LDAPInvalidCredentialsResult as exc:
        try:
            connection.unbind()
        except Exception:
            pass
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            "LDAP bind failed: invalid credentials.",
            retryable=False,
        ) from exc
    except LDAPException as exc:
        try:
            connection.unbind()
        except Exception:
            pass
        message = str(exc).lower()
        code = ConnectorErrorCode.TIMEOUT if "timeout" in message or "timed out" in message else ConnectorErrorCode.UNAVAILABLE
        raise make_connector_error(
            code,
            f"LDAP server connection failed ({type(exc).__name__}).",
            retryable=True,
        ) from exc


def _prepare_ldap_operation(op: str, payload: dict[str, Any], creds: dict[str, Any]) -> dict[str, Any]:
    """Validate an operation before a socket is opened."""
    if op == "search":
        base_dn = str(_pick(payload, "base_dn", "baseDN", "base", default=creds["base_dn"]) or "").strip()
        if not base_dn:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP search requires 'base_dn' (on the node or as the credential default).",
                retryable=False,
            )
        filter_text = str(_pick(payload, "filter", default="(objectClass=*)") or "(objectClass=*)").strip()
        if not filter_text:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP search requires a non-empty 'filter'.",
                retryable=False,
            )
        scope_name = str(_pick(payload, "scope", default="sub") or "sub").strip().lower()
        scope = _SCOPE_BY_NAME.get(scope_name)
        if scope is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP search 'scope' must be base, one, or sub.",
                retryable=False,
            )
        search_attributes: Any = _as_list(_pick(payload, "attributes", default=None)) or ALL_ATTRIBUTES
        size_limit = _int_param(payload, ("size_limit", "sizeLimit", "limit"), 1000, 1, 10000)
        time_limit = _int_param(payload, ("time_limit", "timeLimit"), 30, 1, 3600)
        return {
            "base_dn": base_dn,
            "filter": filter_text,
            "scope": scope,
            "attributes": search_attributes,
            "size_limit": size_limit,
            "time_limit": time_limit,
        }

    if op == "get":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        get_attributes: Any = _as_list(_pick(payload, "attributes", default=None)) or ALL_ATTRIBUTES
        return {"dn": dn, "attributes": get_attributes}

    if op == "compare":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        attribute = _require_text(payload, ("attribute", "attribute_name", "attributeName"), "attribute")
        value = _require_text(payload, ("value", "compare_value", "compareValue"), "value")
        return {"dn": dn, "attribute": attribute, "value": value}

    if op == "create":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        object_classes = _as_list(
            _pick(payload, "object_classes", "objectClasses", "objectClass", "object_class", default=None)
        )
        raw_attributes = _pick(
            payload, "entry_attributes", "entryAttributes", "attributes", "entry", default=None
        )
        if not isinstance(raw_attributes, dict):
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP create requires 'entry_attributes' as an object of attribute values.",
                retryable=False,
            )
        attributes: dict[str, list[str]] = {}
        for name, value in raw_attributes.items():
            if str(name).lower() == "objectclass":
                if not object_classes:
                    object_classes = _as_list(value)
                continue
            attributes[str(name)] = _as_values(value)
        if not object_classes:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP create requires 'object_classes' (or an objectClass entry attribute).",
                retryable=False,
            )
        return {"dn": dn, "object_classes": object_classes, "attributes": attributes}

    if op == "delete":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        return {"dn": dn}

    if op == "rename":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        target_dn = str(
            _pick(payload, "new_dn", "newDN", "target_dn", "targetDN", default="") or ""
        ).strip()
        if target_dn:
            new_rdn, new_superior = _split_first_rdn(target_dn)
        else:
            new_rdn = _require_text(
                payload, ("new_rdn", "newRDN", "relative_dn", "relativeDN"), "new_rdn or new_dn"
            )
            new_superior = str(
                _pick(payload, "new_superior", "newSuperior", default="") or ""
            ).strip()
        delete_old = _as_bool(
            _pick(payload, "delete_old_rdn", "deleteOldRdn", "delete_old_dn"), default=True
        )
        return {
            "dn": dn,
            "new_rdn": new_rdn,
            "new_superior": new_superior,
            "delete_old_rdn": delete_old,
        }

    if op == "update":
        dn = _require_text(payload, ("dn", "distinguished_name", "distinguishedName"), "dn")
        raw_changes = _pick(payload, "changes", "attributes", "entry_attributes", default=None)
        if not isinstance(raw_changes, dict) or not raw_changes:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP update requires 'changes' as a non-empty object of attribute changes.",
                retryable=False,
            )
        default_mod = _CHANGE_BY_NAME.get(
            str(_pick(payload, "change_type", "changeType", "modify_operation", default="replace") or "replace").lower()
        )
        if default_mod is None:
            raise make_connector_error(
                ConnectorErrorCode.BAD_REQUEST,
                "LDAP update 'change_type' must be add, delete, or replace.",
                retryable=False,
            )
        modifications: dict[str, list[tuple[str, list[str]]]] = {}
        for name, value in raw_changes.items():
            mod = default_mod
            if isinstance(value, dict) and ("values" in value or "value" in value or "operation" in value):
                op_name = str(value.get("operation") or "replace").strip().lower()
                mod = _CHANGE_BY_NAME.get(op_name)
                if mod is None:
                    raise make_connector_error(
                        ConnectorErrorCode.BAD_REQUEST,
                        f"LDAP update change for '{name}' has unsupported operation '{op_name}'.",
                        retryable=False,
                    )
                values = value.get("values", value.get("value"))
            else:
                values = value
            modifications[str(name)] = [(mod, _as_values(values))]
        return {"dn": dn, "modifications": modifications}

    raise make_connector_error(
        ConnectorErrorCode.INVALID_OPERATION,
        f"Unsupported LDAP operation '{op}'.",
        retryable=False,
    )


def _int_param(payload: dict[str, Any], names: tuple[str, ...], default: int, low: int, high: int) -> int:
    value = _pick(payload, *names, default=None)
    if value is None or str(value).strip() == "":
        return default
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"LDAP parameter '{names[0]}' must be an integer.",
            retryable=False,
        ) from exc
    if not low <= number <= high:
        raise make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            f"LDAP parameter '{names[0]}' must be between {low} and {high}.",
            retryable=False,
        )
    return number


def _split_first_rdn(dn: str) -> tuple[str, str]:
    """Split ``cn=name,ou=people`` into ``("cn=name", "ou=people")``."""
    escaped = False
    for index, char in enumerate(dn):
        if escaped:
            escaped = False
            continue
        if char == "\\":
            escaped = True
            continue
        if char == ",":
            return dn[:index].strip(), dn[index + 1 :].strip()
    return dn.strip(), ""


def _search_entries(connection: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for response in getattr(connection, "response", None) or []:
        if not isinstance(response, dict):
            continue
        response_type = response.get("type")
        if response_type not in (None, "searchResEntry"):
            continue
        entries.append(
            {
                "dn": response.get("dn", ""),
                "attributes": response.get("attributes", {}) or {},
            }
        )
    return entries


def _run_ldap_operation(op: str, prepared: dict[str, Any], creds: dict[str, Any]) -> dict[str, Any]:
    connection = _open_ldap_connection(creds)
    try:
        if op == "search":
            success = connection.search(
                prepared["base_dn"],
                prepared["filter"],
                search_scope=prepared["scope"],
                attributes=prepared["attributes"],
                size_limit=prepared["size_limit"],
                time_limit=prepared["time_limit"],
            )
            if not success:
                raise _ldap_failure(connection, "search")
            entries = _search_entries(connection)
            return {
                "success": True,
                "operation": "search",
                "entries": entries,
                "count": len(entries),
            }

        if op == "get":
            success = connection.search(
                prepared["dn"],
                "(objectClass=*)",
                search_scope=BASE,
                attributes=prepared["attributes"],
            )
            if not success:
                if _ldap_result_code(connection) in _LDAP_NOT_FOUND_RESULT_CODES:
                    return {
                        "success": True,
                        "operation": "get",
                        "found": False,
                        "dn": prepared["dn"],
                        "entry": None,
                    }
                raise _ldap_failure(connection, "get")
            entries = _search_entries(connection)
            entry = entries[0] if entries else None
            return {
                "success": True,
                "operation": "get",
                "found": entry is not None,
                "dn": prepared["dn"],
                "entry": entry,
            }

        if op == "compare":
            matched = connection.compare(
                prepared["dn"], prepared["attribute"], prepared["value"]
            )
            if matched is None:
                raise _ldap_failure(connection, "compare")
            if matched is False and _ldap_result_code(connection) in _LDAP_NOT_FOUND_RESULT_CODES:
                raise _ldap_failure(connection, "compare")
            return {
                "success": True,
                "operation": "compare",
                "dn": prepared["dn"],
                "attribute": prepared["attribute"],
                "matched": bool(matched),
            }

        if op == "create":
            success = connection.add(
                prepared["dn"],
                object_class=prepared["object_classes"],
                attributes=prepared["attributes"],
            )
            if not success:
                raise _ldap_failure(connection, "create")
            return {
                "success": True,
                "operation": "create",
                "created": True,
                "dn": prepared["dn"],
            }

        if op == "delete":
            success = connection.delete(prepared["dn"])
            if not success:
                raise _ldap_failure(connection, "delete")
            return {
                "success": True,
                "operation": "delete",
                "deleted": True,
                "dn": prepared["dn"],
            }

        if op == "rename":
            success = connection.modify_dn(
                prepared["dn"],
                prepared["new_rdn"],
                delete_old_dn=prepared["delete_old_rdn"],
                new_superior=prepared["new_superior"] or None,
            )
            if not success:
                raise _ldap_failure(connection, "rename")
            new_dn = (
                f"{prepared['new_rdn']},{prepared['new_superior']}"
                if prepared["new_superior"]
                else prepared["new_rdn"]
            )
            return {
                "success": True,
                "operation": "rename",
                "renamed": True,
                "dn": prepared["dn"],
                "new_dn": new_dn,
            }

        if op == "update":
            success = connection.modify(prepared["dn"], prepared["modifications"])
            if not success:
                raise _ldap_failure(connection, "update")
            return {
                "success": True,
                "operation": "update",
                "updated": True,
                "dn": prepared["dn"],
                "modified_attributes": sorted(prepared["modifications"]),
            }

        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            f"Unsupported LDAP operation '{op}'.",
            retryable=False,
        )
    except LDAPInvalidCredentialsResult as exc:
        raise make_connector_error(
            ConnectorErrorCode.AUTH_FAILED,
            "LDAP operation was rejected: invalid credentials.",
            retryable=False,
        ) from exc
    except LDAPException as exc:
        message = str(exc).lower()
        code = ConnectorErrorCode.TIMEOUT if "timeout" in message or "timed out" in message else ConnectorErrorCode.PROVIDER_ERROR
        raise make_connector_error(
            code,
            f"LDAP {op} failed ({type(exc).__name__}).",
            retryable=code is ConnectorErrorCode.TIMEOUT,
        ) from exc
    finally:
        try:
            connection.unbind()
        except Exception:
            pass


class LDAPConnector(ConnectorSDK):
    """Native LDAP connector backed by the installed ``ldap3`` package."""

    connector_id = "ldap"
    display_name = "LDAP"
    description = (
        "Search, read, compare, create, delete, rename, and update entries in an "
        "LDAP directory over LDAP/LDAPS/StartTLS."
    )
    category = ConnectorCategory.API
    version = _LDAP_DEFINITION_VERSION

    def __init__(self) -> None:
        super().__init__(self.connector_id, self.display_name, self.description)
        self.credentials: dict[str, Any] = {}

    @property
    def node_types(self) -> list[str]:
        return ["ldap"]

    async def connect(self, config: dict[str, Any]) -> bool:
        self.credentials = config or {}
        try:
            _normalise_ldap_credentials(self.credentials)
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
        start = time.perf_counter()
        try:
            normalised = _normalise_ldap_credentials(creds or {})
            await asyncio.to_thread(self._bind_only, normalised)
            elapsed = round((time.perf_counter() - start) * 1000, 2)
            return {
                "ok": True,
                "message": "Successfully bound to the LDAP directory.",
                "latency_ms": elapsed,
            }
        except Exception as exc:
            return {"ok": False, "message": f"LDAP connection test failed: {exc}"}

    @staticmethod
    def _bind_only(creds: dict[str, Any]) -> None:
        connection = _open_ldap_connection(creds)
        connection.unbind()

    async def op_health_check(self) -> ConnectorHealthCheck:
        start = time.perf_counter()
        try:
            normalised = _normalise_ldap_credentials(self.credentials or {})
            await asyncio.to_thread(self._bind_only, normalised)
        except ConnectorError as exc:
            return ConnectorHealthCheck(healthy=False, message=str(exc))
        except Exception as exc:
            return ConnectorHealthCheck(
                healthy=False,
                message=f"LDAP health check failed ({type(exc).__name__}).",
            )
        return ConnectorHealthCheck(
            healthy=True,
            message="LDAP bind succeeded.",
            latency_ms=round((time.perf_counter() - start) * 1000, 2),
        )

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raw_payload = payload or {}
        op = (operation or "").strip().lower()
        payload_operation = str(raw_payload.get("operation") or "").strip().lower()
        if op in ("", "execute") and payload_operation:
            op = payload_operation
        op = {
            "add": "create",
            "modify": "update",
            "read": "get",
        }.get(op, op)
        if op not in {"search", "get", "compare", "create", "delete", "rename", "update"}:
            raise make_connector_error(
                ConnectorErrorCode.INVALID_OPERATION,
                f"Unsupported LDAP operation '{operation}'.",
                retryable=False,
            )

        raw_creds = (((context or {}).get("credentials") or {}).get("ldap") or {})
        normalised = _normalise_ldap_credentials(raw_creds)
        prepared = _prepare_ldap_operation(op, raw_payload, normalised)
        return await asyncio.to_thread(_run_ldap_operation, op, prepared, normalised)


def _ldap_operation(
    key: str,
    display_name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str],
    *,
    retryable: bool,
    idempotency: str,
) -> ConnectorOperationV1:
    return ConnectorOperationV1(
        connector_key="ldap",
        connector_version=_LDAP_DEFINITION_VERSION,
        operation_key=key,
        operation_version=_LDAP_OPERATION_VERSION,
        display_name=display_name,
        description=description,
        input_schema={
            "type": "object",
            "properties": properties,
            "required": required,
        },
        output_schema={"type": "object"},
        credential_require="ldap",
        retryable=retryable,
        idempotency=idempotency,
        node_types=["ldap"],
    )


def _ldap_operations() -> dict[str, ConnectorOperationV1]:
    dn_prop = {"type": "string", "title": "Distinguished Name"}
    attributes_prop = {
        "type": "array",
        "title": "Attributes",
        "items": {"type": "string"},
        "description": "Attribute names to return; omit for all user attributes.",
    }
    return {
        "search": _ldap_operation(
            "search",
            "Search",
            "Search a base DN with an LDAP filter.",
            {
                "base_dn": {"type": "string", "title": "Base DN"},
                "filter": {"type": "string", "title": "Filter", "default": "(objectClass=*)"},
                "scope": {"type": "string", "title": "Scope", "enum": ["base", "one", "sub"], "default": "sub"},
                "attributes": attributes_prop,
                "size_limit": {"type": "integer", "title": "Size Limit", "default": 1000},
            },
            [],
            retryable=True,
            idempotency="idempotent",
        ),
        "get": _ldap_operation(
            "get",
            "Get Entry",
            "Read one entry by distinguished name.",
            {"dn": dn_prop, "attributes": attributes_prop},
            ["dn"],
            retryable=True,
            idempotency="idempotent",
        ),
        "compare": _ldap_operation(
            "compare",
            "Compare",
            "Compare an entry attribute with a value.",
            {
                "dn": dn_prop,
                "attribute": {"type": "string", "title": "Attribute"},
                "value": {"type": "string", "title": "Value"},
            },
            ["dn", "attribute", "value"],
            retryable=True,
            idempotency="idempotent",
        ),
        "create": _ldap_operation(
            "create",
            "Create Entry",
            "Add a new entry with object classes and attributes.",
            {
                "dn": dn_prop,
                "object_classes": {"type": "array", "items": {"type": "string"}, "title": "Object Classes"},
                "entry_attributes": {"type": "object", "title": "Entry Attributes"},
            },
            ["dn", "object_classes", "entry_attributes"],
            retryable=False,
            idempotency="non_idempotent",
        ),
        "delete": _ldap_operation(
            "delete",
            "Delete Entry",
            "Delete one leaf entry by distinguished name.",
            {"dn": dn_prop},
            ["dn"],
            retryable=False,
            idempotency="conditionally_idempotent",
        ),
        "rename": _ldap_operation(
            "rename",
            "Rename / Move Entry",
            "Rename or move an entry (modify DN).",
            {
                "dn": dn_prop,
                "new_dn": {"type": "string", "title": "New DN"},
                "new_rdn": {"type": "string", "title": "New RDN"},
                "new_superior": {"type": "string", "title": "New Superior DN"},
                "delete_old_rdn": {"type": "boolean", "title": "Delete Old RDN", "default": True},
            },
            ["dn"],
            retryable=False,
            idempotency="non_idempotent",
        ),
        "update": _ldap_operation(
            "update",
            "Update Entry",
            "Add, delete, or replace entry attribute values.",
            {
                "dn": dn_prop,
                "changes": {"type": "object", "title": "Attribute Changes"},
                "change_type": {
                    "type": "string",
                    "title": "Default Change Type",
                    "enum": ["add", "delete", "replace"],
                    "default": "replace",
                },
            },
            ["dn", "changes"],
            retryable=False,
            idempotency="conditionally_idempotent",
        ),
    }


def _build_ldap_definition() -> ConnectorDefinitionV1:
    return ConnectorDefinitionV1(
        connector_key="ldap",
        display_name="LDAP",
        description=(
            "Native LDAP directory operations (ldap3): search/get, compare, create, "
            "delete, rename, and update over LDAP, LDAPS, or StartTLS."
        ),
        category="developer",
        connector_version=_LDAP_DEFINITION_VERSION,
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=_ldap_operations(),
        triggers={},
        credential_types={
            "ldap": CredentialTypeV1(
                type_key="ldap",
                display_name="LDAP Credentials",
                description=(
                    "LDAP server host/port, optional bind DN and password, and the "
                    "default search base. Use use_ssl or start_tls for transport security."
                ),
                secret_fields=["bind_password"],
                validation_schema={
                    "type": "object",
                    "properties": {
                        "host": {"type": "string", "title": "Host"},
                        "port": {"type": "integer", "title": "Port", "default": 389},
                        "use_ssl": {"type": "boolean", "title": "Use LDAPS", "default": False},
                        "start_tls": {"type": "boolean", "title": "Use StartTLS", "default": False},
                        "bind_dn": {"type": "string", "title": "Bind DN"},
                        "bind_password": {"type": "string", "title": "Bind Password", "format": "password"},
                        "base_dn": {"type": "string", "title": "Default Base DN"},
                        "tls_verify": {"type": "boolean", "title": "Verify TLS Certificate", "default": True},
                        "ca_cert_file": {"type": "string", "title": "CA Certificate File"},
                        "connect_timeout_seconds": {"type": "number", "title": "Connect Timeout", "default": 10},
                        "receive_timeout_seconds": {"type": "number", "title": "Receive Timeout", "default": 30},
                    },
                    "required": ["host"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_30",
            "protocol": "ldap",
            "driver": "ldap3",
            "unsupported_operations": sorted(LDAP_UNSUPPORTED_OPERATIONS),
        },
        icon="users",
    )


def build_batch30_ldap_connector() -> tuple[ConnectorSDK, ConnectorDefinitionV1]:
    """Build the native LDAP connector instance and its definition."""
    return LDAPConnector(), _build_ldap_definition()


def build_batch30_ldap_connectors() -> list[tuple[ConnectorSDK, ConnectorDefinitionV1]]:
    """List form of :func:`build_batch30_ldap_connector` for tuple-based registration."""
    return [build_batch30_ldap_connector()]


__all__ = [
    "BATCH30_CATALOG_KEYS",
    "BATCH30_SQL_CATALOG_KEYS",
    "BATCH30_KEYS",
    "BATCH30_CONNECTOR_ALIASES",
    "MICROSOFT_SQL_CATALOG_KEY",
    "MICROSOFT_SQL_CONNECTOR_KEY",
    "MICROSOFT_SQL_ALIAS",
    "UNSUPPORTED_BATCH30_KEYS",
    "NATIVE_SQL_UNSUPPORTED_OPERATIONS",
    "LDAP_UNSUPPORTED_OPERATIONS",
    "LDAPConnector",
    "build_batch30_connectors",
    "build_batch30_microsoft_sql_alias",
    "build_batch30_ldap_connector",
    "build_batch30_ldap_connectors",
    "resolve_batch30_connector_key",
]
