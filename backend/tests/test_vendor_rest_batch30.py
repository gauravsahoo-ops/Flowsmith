"""Focused contract tests for native database/directory batch 30.

The tests prove that CrateDB and QuestDB use the PostgreSQL wire-protocol
provider with credentials from the node context, that LDAP uses ldap3, and
that neither path has an HTTP fallback or a synthetic success branch.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from ldap3 import BASE, MODIFY_REPLACE, SUBTREE
from ldap3.core.exceptions import LDAPSocketOpenError
from sqlalchemy.engine import make_url

from app.connectors import ConnectorError, ConnectorErrorCode, make_connector_error
from app.connectors.database_native import (
    CRATE_DB_SPEC,
    QUEST_DB_SPEC,
    CrateDBConnector,
    QuestDBConnector,
)
from app.connectors.registry import validate_definition
from app.connectors.vendor_rest_batch30 import (
    BATCH30_CATALOG_KEYS,
    BATCH30_CONNECTOR_ALIASES,
    BATCH30_SQL_CATALOG_KEYS,
    LDAP_UNSUPPORTED_OPERATIONS,
    MICROSOFT_SQL_ALIAS,
    UNSUPPORTED_BATCH30_KEYS,
    LDAPConnector,
    build_batch30_connectors,
    build_batch30_ldap_connector,
    build_batch30_microsoft_sql_alias,
    resolve_batch30_connector_key,
)

_SQL_CASES = (
    (CrateDBConnector, CRATE_DB_SPEC, "information_schema"),
    (QuestDBConnector, QUEST_DB_SPEC, "tables()"),
)

_DN = "cn=alice,ou=people,dc=example,dc=com"


def _sql_creds() -> dict[str, Any]:
    return {
        "host": "db.internal.example",
        "port": 5432,
        "database": "flowsmith",
        "user": "flowsmith_app",
        "password": "p@ss:word/with?chars",
        "sslmode": "require",
        # A stray REST endpoint must never be used by the native connector.
        "endpoint_url": "https://rest-endpoint.invalid/api",
    }


def _ldap_creds() -> dict[str, Any]:
    return {
        "host": "ldap.internal.example",
        "port": 636,
        "use_ssl": True,
        "bind_dn": "cn=service,ou=people,dc=example,dc=com",
        "bind_password": "bind-secret",
        "base_dn": "ou=people,dc=example,dc=com",
        "tls_verify": True,
        "endpoint_url": "https://should-not-be-used.invalid",
    }


class FakeLDAPConnection:
    def __init__(self) -> None:
        self.opened = False
        self.bound = False
        self.unbind_count = 0
        self.start_tls_calls = 0
        self.search_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.compare_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.add_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.delete_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.modify_dn_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.modify_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.response: list[dict[str, Any]] = []
        self.result: dict[str, Any] = {"result": 0, "description": "success"}
        self.bind_result = True
        self.search_result = True
        self.compare_result = True
        self.add_result = True
        self.delete_result = True
        self.rename_result = True
        self.modify_result = True
        self.start_tls_result = True

    def open(self) -> None:
        self.opened = True

    def start_tls(self) -> bool:
        self.start_tls_calls += 1
        return self.start_tls_result

    def bind(self) -> bool:
        self.bound = self.bind_result
        return self.bind_result

    def unbind(self) -> None:
        self.unbind_count += 1

    def search(self, *args: Any, **kwargs: Any) -> bool:
        self.search_calls.append((args, kwargs))
        return self.search_result

    def compare(self, *args: Any, **kwargs: Any) -> bool:
        self.compare_calls.append((args, kwargs))
        return self.compare_result

    def add(self, *args: Any, **kwargs: Any) -> bool:
        self.add_calls.append((args, kwargs))
        return self.add_result

    def delete(self, *args: Any, **kwargs: Any) -> bool:
        self.delete_calls.append((args, kwargs))
        return self.delete_result

    def modify_dn(self, *args: Any, **kwargs: Any) -> bool:
        self.modify_dn_calls.append((args, kwargs))
        return self.rename_result

    def modify(self, *args: Any, **kwargs: Any) -> bool:
        self.modify_calls.append((args, kwargs))
        return self.modify_result


def _install_ldap_mocks(monkeypatch: pytest.MonkeyPatch, fake: FakeLDAPConnection):
    import app.connectors.vendor_rest_batch30 as batch30

    server_cls = Mock()
    connection_cls = Mock(return_value=fake)
    monkeypatch.setattr(batch30, "Server", server_cls)
    monkeypatch.setattr(batch30, "Connection", connection_cls)
    return server_cls, connection_cls


# ---------------------------------------------------------------------------
# definitions / builders
# ---------------------------------------------------------------------------


def test_batch30_builds_cratedb_and_questdb_with_four_operations_each():
    pairs = build_batch30_connectors()
    assert [connector.connector_id for connector, _definition in pairs] == [
        "crate_db",
        "quest_db",
    ]
    for connector, definition in pairs:
        validate_definition(definition)
        assert definition.connector_key == connector.connector_id
        assert definition.category == "database"
        assert definition.metadata["implementation"] == "native"
        assert definition.metadata["protocol"] == "postgresql-wire"
        assert "psycopg" in definition.metadata["driver"]
        assert set(definition.operations) == {
            "query",
            "execute",
            "list_tables",
            "describe_table",
        }
        assert len(definition.operations) == 4
        credential = definition.credential_types[connector.connector_id]
        fields = credential.validation_schema["properties"]
        assert {"host", "port", "database", "user", "password", "sslmode"} <= set(fields)
        assert "endpoint_url" not in fields
        assert credential.secret_fields == ["password"]
        for operation in definition.operations.values():
            assert operation.credential_require == connector.connector_id
            assert operation.node_types == [connector.connector_id]


def test_batch30_no_longer_defines_a_timescale_connector():
    """TimescaleDB stays an alias to the existing postgres connector."""
    assert "timescale_db" not in BATCH30_CATALOG_KEYS
    assert "timescale_db" not in BATCH30_SQL_CATALOG_KEYS
    assert "timescale_db" not in {
        connector.connector_id for connector, _definition in build_batch30_connectors()
    }

    import app.connectors.database_native as database_native

    assert not hasattr(database_native, "TimescaleDBConnector")
    assert "timescale_db" not in database_native.NATIVE_SQL_SPECS


def test_batch30_keys_are_all_served_and_no_catalog_only_remainder():
    definitions = {
        definition.connector_key: definition
        for _connector, definition in build_batch30_connectors()
    }
    definitions["ldap"] = build_batch30_ldap_connector()[1]
    assert set(definitions) == BATCH30_CATALOG_KEYS - {"microsoft_sql"}
    assert BATCH30_SQL_CATALOG_KEYS == {"crate_db", "quest_db"}
    assert UNSUPPORTED_BATCH30_KEYS == {}
    assert MICROSOFT_SQL_ALIAS == "mssql"


def test_microsoft_sql_resolves_to_existing_mssql_connector():
    assert BATCH30_CONNECTOR_ALIASES == {"microsoft_sql": "mssql"}
    assert resolve_batch30_connector_key("microsoft_sql") == "mssql"
    assert resolve_batch30_connector_key("crate_db") == "crate_db"

    connector, definition = build_batch30_microsoft_sql_alias()
    assert connector.connector_id == "mssql"
    assert definition.connector_key == "mssql"
    assert "microsoft_sql" in BATCH30_CATALOG_KEYS
    assert "microsoft_sql" not in {
        item.connector_id for item, _definition in build_batch30_connectors()
    }


def test_ldap_definition_has_native_seven_operation_contract():
    connector, definition = build_batch30_ldap_connector()
    validate_definition(definition)
    assert connector.connector_id == "ldap"
    assert definition.connector_key == "ldap"
    assert definition.metadata["protocol"] == "ldap"
    assert definition.metadata["driver"] == "ldap3"
    assert set(definition.operations) == {
        "search",
        "get",
        "compare",
        "create",
        "delete",
        "rename",
        "update",
    }
    assert len(definition.operations) == 7
    credential = definition.credential_types["ldap"]
    fields = credential.validation_schema["properties"]
    assert {"host", "port", "bind_dn", "bind_password", "base_dn", "use_ssl", "start_tls"} <= set(fields)
    assert credential.secret_fields == ["bind_password"]
    assert "endpoint_url" not in fields
    assert "subtree_delete" in LDAP_UNSUPPORTED_OPERATIONS
    assert "password_modify" in LDAP_UNSUPPORTED_OPERATIONS
    assert "sasl_bind" in LDAP_UNSUPPORTED_OPERATIONS


# ---------------------------------------------------------------------------
# SQL: credentials, DSN mapping, and real provider calls
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_query_uses_credential_fields_and_provider_query(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.query = AsyncMock(
        return_value={"rows": [{"value": 1}], "count": 1, "truncated": False}
    )
    creds = _sql_creds()

    result = await connector.op_execute(
        "query",
        {"sql": "SELECT :value AS value", "params": {"value": 1}, "max_rows": 25},
        {"credentials": {spec.key: creds}},
    )

    assert result == {"rows": [{"value": 1}], "count": 1, "truncated": False}
    connector._provider.query.assert_awaited_once()
    args, kwargs = connector._provider.query.await_args
    provider_creds, sql, params = args
    assert sql == "SELECT :value AS value"
    assert params == {"value": 1}
    assert kwargs["max_rows"] == 25

    dsn = provider_creds["dsn"]
    assert dsn.startswith("postgresql+psycopg://")
    assert "rest-endpoint" not in dsn
    parsed = make_url(dsn)
    assert parsed.drivername == "postgresql+psycopg"
    assert parsed.host == creds["host"]
    assert parsed.port == creds["port"]
    assert parsed.database == creds["database"]
    assert parsed.username == creds["user"]
    assert parsed.password == creds["password"]
    assert parsed.query["sslmode"] == creds["sslmode"]


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_execute_uses_provider_execute_path(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.execute = AsyncMock(return_value={"affected_rows": 3})

    result = await connector.op_execute(
        "execute",
        {"sql": "UPDATE events SET status = :status", "params": {"status": "done"}},
        {"credentials": {spec.key: _sql_creds()}},
    )

    assert result == {"affected_rows": 3}
    connector._provider.execute.assert_awaited_once()
    args, _kwargs = connector._provider.execute.await_args
    assert args[0]["dsn"].startswith("postgresql+psycopg://")
    assert args[1] == "UPDATE events SET status = :status"
    assert args[2] == {"status": "done"}


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_missing_credentials_raise_typed_not_configured(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.query = AsyncMock()
    full = _sql_creds()
    for missing in ("host", "database", "user", "password"):
        creds = dict(full)
        creds.pop(missing)
        with pytest.raises(ConnectorError) as exc_info:
            await connector.op_execute(
                "query",
                {"sql": "SELECT 1"},
                {"credentials": {spec.key: creds}},
            )
        assert exc_info.value.code == ConnectorErrorCode.NOT_CONFIGURED.value
        assert missing in str(exc_info.value)
    connector._provider.query.assert_not_awaited()


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_rejects_url_host_and_bad_sslmode(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.query = AsyncMock()

    url_host = {**_sql_creds(), "host": "https://rest-endpoint.invalid"}
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "query",
            {"sql": "SELECT 1"},
            {"credentials": {spec.key: url_host}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value

    bad_ssl = {**_sql_creds(), "sslmode": "please"}
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "query",
            {"sql": "SELECT 1"},
            {"credentials": {spec.key: bad_ssl}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    connector._provider.query.assert_not_awaited()


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_provider_errors_are_typed_and_never_faked(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.query = AsyncMock(
        side_effect=make_connector_error(
            ConnectorErrorCode.BAD_REQUEST,
            "PostgreSQL query failed: password authentication failed for user 'flowsmith_app'",
            retryable=False,
        )
    )
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "query",
            {"sql": "SELECT 1"},
            {"credentials": {spec.key: _sql_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value

    connector._provider.query = AsyncMock(side_effect=RuntimeError("boom"))
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "query",
            {"sql": "SELECT 1"},
            {"credentials": {spec.key: _sql_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.PROVIDER_ERROR.value


@pytest.mark.parametrize(("connector_cls", "spec", "_catalog_marker"), _SQL_CASES)
@pytest.mark.asyncio
async def test_sql_unsupported_operation_is_typed(
    connector_cls, spec, _catalog_marker
):
    connector = connector_cls()
    connector._provider.query = AsyncMock()
    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "insert_rows",
            {"table": "events", "rows": [{"id": 1}]},
            {"credentials": {spec.key: _sql_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.INVALID_OPERATION.value
    connector._provider.query.assert_not_awaited()


# ---------------------------------------------------------------------------
# SQL: catalog operations
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cratedb_list_tables_queries_information_schema():
    connector = CrateDBConnector()
    connector._provider.query = AsyncMock(
        return_value={
            "rows": [
                {"table_schema": "doc", "table_name": "events"},
                {"table_schema": "doc", "table_name": "users"},
            ],
            "count": 2,
        }
    )

    result = await connector.op_execute(
        "list_tables",
        {},
        {"credentials": {"crate_db": _sql_creds()}},
    )

    assert result == {"tables": ["events", "users"], "count": 2}
    args, _kwargs = connector._provider.query.await_args
    assert "information_schema.tables" in args[1]
    assert "table_type = 'BASE TABLE'" in args[1]
    assert "endpoint_url" not in args[1]


@pytest.mark.asyncio
async def test_questdb_list_tables_queries_tables_function():
    connector = QuestDBConnector()
    connector._provider.query = AsyncMock(
        return_value={"rows": [{"table_name": "trades"}, {"table_name": "prices"}], "count": 2}
    )

    result = await connector.op_execute(
        "list_tables",
        {},
        {"credentials": {"quest_db": _sql_creds()}},
    )

    assert result == {"tables": ["prices", "trades"], "count": 2}
    args, _kwargs = connector._provider.query.await_args
    assert "tables()" in args[1]


@pytest.mark.asyncio
async def test_cratedb_describe_table_binds_table_and_schema():
    connector = CrateDBConnector()
    connector._provider.query = AsyncMock(
        return_value={
            "rows": [
                {
                    "column_name": "id",
                    "data_type": "integer",
                    "is_nullable": "NO",
                    "column_default": None,
                },
                {
                    "column_name": "label",
                    "data_type": "text",
                    "is_nullable": "YES",
                    "column_default": None,
                },
            ],
            "count": 2,
        }
    )

    result = await connector.op_execute(
        "describe_table",
        {"table": "events", "schema": "doc"},
        {"credentials": {"crate_db": _sql_creds()}},
    )

    assert result["table"] == "events"
    assert result["schema"] == "doc"
    assert [column["name"] for column in result["columns"]] == ["id", "label"]
    assert result["columns"][0]["nullable"] is False
    assert result["columns"][1]["nullable"] is True
    args, _kwargs = connector._provider.query.await_args
    assert "information_schema.columns" in args[1]
    assert args[2] == {"table": "events", "schema": "doc"}


@pytest.mark.asyncio
async def test_questdb_describe_table_uses_table_columns_function():
    connector = QuestDBConnector()
    connector._provider.query = AsyncMock(
        return_value={
            "rows": [
                {
                    "column_name": "ts",
                    "data_type": "timestamp",
                    "indexed": False,
                    "designated": True,
                }
            ],
            "count": 1,
        }
    )

    result = await connector.op_execute(
        "describe_table",
        {"table": "trades"},
        {"credentials": {"quest_db": _sql_creds()}},
    )

    assert result["table"] == "trades"
    assert result["schema"] is None
    assert result["columns"][0]["name"] == "ts"
    assert result["columns"][0]["designated_timestamp"] is True
    args, _kwargs = connector._provider.query.await_args
    assert "table_columns('trades')" in args[1]


@pytest.mark.asyncio
async def test_sql_describe_empty_result_is_not_faked_as_success():
    connector = CrateDBConnector()
    connector._provider.query = AsyncMock(return_value={"rows": [], "count": 0})

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "describe_table",
            {"table": "missing"},
            {"credentials": {"crate_db": _sql_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.NOT_FOUND.value


@pytest.mark.asyncio
async def test_sql_describe_rejects_non_identifier_table_before_connecting():
    connector = QuestDBConnector()
    connector._provider.query = AsyncMock()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "describe_table",
            {"table": "trades; DROP TABLE trades"},
            {"credentials": {"quest_db": _sql_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    connector._provider.query.assert_not_awaited()


# ---------------------------------------------------------------------------
# LDAP: credentials and real ldap3 call paths
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ldap_search_opens_bound_connection_and_returns_entries(monkeypatch):
    fake = FakeLDAPConnection()
    fake.response = [
        {
            "type": "searchResEntry",
            "dn": _DN,
            "attributes": {"cn": ["alice"], "mail": ["alice@example.com"]},
        }
    ]
    server_cls, connection_cls = _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()
    creds = _ldap_creds()

    result = await connector.op_execute(
        "search",
        {"filter": "(uid=alice)", "attributes": ["cn", "mail"]},
        {"credentials": {"ldap": creds}},
    )

    assert result["success"] is True
    assert result["count"] == 1
    assert result["entries"][0]["dn"] == _DN
    assert result["entries"][0]["attributes"]["cn"] == ["alice"]
    assert fake.opened is True
    assert fake.bound is True
    assert fake.unbind_count == 1

    assert server_cls.call_args.args[0] == creds["host"]
    assert "should-not-be-used" not in str(server_cls.call_args)
    assert server_cls.call_args.kwargs["port"] == creds["port"]
    assert server_cls.call_args.kwargs["use_ssl"] is True
    assert connection_cls.call_args.kwargs["user"] == creds["bind_dn"]
    assert connection_cls.call_args.kwargs["password"] == creds["bind_password"]

    args, kwargs = fake.search_calls[0]
    assert args == (creds["base_dn"], "(uid=alice)")
    assert kwargs["search_scope"] == SUBTREE
    assert kwargs["attributes"] == ["cn", "mail"]


@pytest.mark.asyncio
async def test_ldap_get_uses_base_scope_and_reports_missing_entry(monkeypatch):
    fake = FakeLDAPConnection()
    fake.response = [
        {"type": "searchResEntry", "dn": _DN, "attributes": {"cn": ["alice"]}}
    ]
    _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()

    result = await connector.op_execute(
        "get",
        {"dn": _DN},
        {"credentials": {"ldap": _ldap_creds()}},
    )

    assert result["found"] is True
    assert result["entry"]["dn"] == _DN
    args, kwargs = fake.search_calls[0]
    assert args == (_DN, "(objectClass=*)")
    assert kwargs["search_scope"] == BASE

    fake.response = []
    fake.search_result = False
    fake.result = {"result": 32, "description": "noSuchObject"}
    result = await connector.op_execute(
        "get",
        {"dn": _DN},
        {"credentials": {"ldap": _ldap_creds()}},
    )
    assert result["found"] is False
    assert result["entry"] is None


@pytest.mark.asyncio
async def test_ldap_compare_create_delete_rename_update_use_native_calls(monkeypatch):
    fake = FakeLDAPConnection()
    _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()
    credentials = {"credentials": {"ldap": _ldap_creds()}}

    compare_result = await connector.op_execute(
        "compare",
        {"dn": _DN, "attribute": "mail", "value": "alice@example.com"},
        credentials,
    )
    assert compare_result["matched"] is True
    assert fake.compare_calls[0][0] == (_DN, "mail", "alice@example.com")

    create_result = await connector.op_execute(
        "create",
        {
            "dn": _DN,
            "object_classes": ["inetOrgPerson"],
            "entry_attributes": {"cn": ["alice"], "sn": "example"},
        },
        credentials,
    )
    assert create_result["created"] is True
    args, kwargs = fake.add_calls[0]
    assert args == (_DN,)
    assert kwargs["object_class"] == ["inetOrgPerson"]
    assert kwargs["attributes"] == {"cn": ["alice"], "sn": ["example"]}

    delete_result = await connector.op_execute(
        "delete", {"dn": _DN}, credentials
    )
    assert delete_result["deleted"] is True
    assert fake.delete_calls[0][0] == (_DN,)

    rename_result = await connector.op_execute(
        "rename",
        {"dn": _DN, "new_dn": "cn=alice2,ou=people,dc=example,dc=com"},
        credentials,
    )
    assert rename_result["renamed"] is True
    args, kwargs = fake.modify_dn_calls[0]
    assert args == (_DN, "cn=alice2")
    assert kwargs["new_superior"] == "ou=people,dc=example,dc=com"

    update_result = await connector.op_execute(
        "update",
        {"dn": _DN, "changes": {"mail": "new@example.com"}},
        credentials,
    )
    assert update_result["updated"] is True
    args = fake.modify_calls[0][0]
    assert args[0] == _DN
    assert args[1] == {"mail": [(MODIFY_REPLACE, ["new@example.com"])]}


@pytest.mark.asyncio
async def test_ldap_starttls_is_used_when_configured(monkeypatch):
    fake = FakeLDAPConnection()
    server_cls, _connection_cls = _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()
    creds = {**_ldap_creds(), "use_ssl": False, "port": 389, "start_tls": True}

    await connector.op_execute("search", {}, {"credentials": {"ldap": creds}})

    assert server_cls.call_args.kwargs["use_ssl"] is False
    assert fake.start_tls_calls == 1


@pytest.mark.asyncio
async def test_ldap_missing_credentials_and_parameters_never_connect(monkeypatch):
    fake = FakeLDAPConnection()
    _server_cls, connection_cls = _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search",
            {},
            {"credentials": {"ldap": {"bind_dn": "cn=service", "bind_password": "x"}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.NOT_CONFIGURED.value

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search",
            {},
            {"credentials": {"ldap": {**_ldap_creds(), "base_dn": ""}}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "update",
            {},
            {"credentials": {"ldap": _ldap_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    connection_cls.assert_not_called()


@pytest.mark.asyncio
async def test_ldap_invalid_bind_is_typed_auth_failure(monkeypatch):
    fake = FakeLDAPConnection()
    fake.bind_result = False
    fake.result = {"result": 49, "description": "invalidCredentials"}
    _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search",
            {},
            {"credentials": {"ldap": _ldap_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.AUTH_FAILED.value
    assert fake.unbind_count == 1


@pytest.mark.asyncio
async def test_ldap_socket_error_is_typed_unavailable(monkeypatch):
    fake = FakeLDAPConnection()
    fake.open = Mock(side_effect=LDAPSocketOpenError("connection refused"))
    _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "search",
            {},
            {"credentials": {"ldap": _ldap_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.UNAVAILABLE.value
    assert exc_info.value.retryable is True


@pytest.mark.asyncio
async def test_ldap_failed_add_is_not_returned_as_success(monkeypatch):
    fake = FakeLDAPConnection()
    fake.add_result = False
    fake.result = {"result": 65, "description": "objectClassViolation"}
    _install_ldap_mocks(monkeypatch, fake)
    connector = LDAPConnector()

    with pytest.raises(ConnectorError) as exc_info:
        await connector.op_execute(
            "create",
            {
                "dn": _DN,
                "object_classes": ["inetOrgPerson"],
                "entry_attributes": {"cn": "alice"},
            },
            {"credentials": {"ldap": _ldap_creds()}},
        )
    assert exc_info.value.code == ConnectorErrorCode.BAD_REQUEST.value
    assert fake.unbind_count == 1
