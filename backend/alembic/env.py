import sys
from pathlib import Path
from logging.config import fileConfig

from sqlalchemy import engine_from_config
from sqlalchemy import pool, text

from alembic import context

# Add the backend directory to sys.path so we can import app modules
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import logging
from app.config import get_settings
from app.db import Base, FLOWSMITH_MIGRATION_LOCK_ID, _normalize_db_url

logger = logging.getLogger("flowsmith.alembic")

# Import all models so Base.metadata knows about them
from app.models import (  # noqa: F401
    AuditEvent, Credential, CredentialShare, CredentialUserConnection, DataTable, DataTableColumn, DataTableRow, Execution, ExecutionEvent, FileRecord, Job,
    OAuthState, Organization, OrganizationMember, Workspace, SourceControlConfig, SecretVaultConfig, ConnectorVersionArtifact, TriggerSubscription,
    WorkspaceMember, WorkflowVersionRecord, WorkflowShare,
    WebhookTrigger, ScheduleTrigger, WebhookDelivery,
    User, WorkflowRecord, RagCollection, PasswordResetToken, WorkflowTest,
    Environment, UserAPIKey, WorkflowTemplate,
)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Programmatic callers may be migrating a different database from the CLI
# default. Passing the URL directly also preserves percent-encoded credentials.
db_url = config.attributes.get("connection_url") or _normalize_db_url(get_settings().database_url)

# Interpret the config file for Python logging.
# This line sets up loggers basically.
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Add your model's MetaData object here
# for 'autogenerate' support
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    context.configure(
        url=db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode with PostgreSQL advisory locking."""
    connectable = engine_from_config(
        {**config.get_section(config.config_ini_section, {}), "sqlalchemy.url": db_url},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        is_postgres = connection.dialect.name == "postgresql"
        lock_id = FLOWSMITH_MIGRATION_LOCK_ID
        acquired = False
        if is_postgres:
            # A live migration can appear idle between statements. PostgreSQL
            # releases session locks on disconnect. Wait for the owner or let
            # lock_timeout abort this startup so the orchestrator can retry.
            connection.execute(text("SET lock_timeout = '60s'"))
            connection.execute(text(f"SELECT pg_advisory_lock({lock_id})"))
            acquired = True

            # Advisory-lock queries autobegin a SQLAlchemy transaction. If we
            # leave it open, Alembic treats it as an external transaction and
            # skips its own commit, so DDL is rolled back when the connection
            # closes. Session-level advisory locks survive this commit.
            if connection.in_transaction():
                connection.commit()

        try:
            context.configure(
                connection=connection,
                target_metadata=target_metadata,
                compare_type=True,
            )

            with context.begin_transaction():
                context.run_migrations()
        finally:
            if is_postgres and acquired:
                try:
                    connection.execute(text(f"SELECT pg_advisory_unlock({lock_id})"))
                    logger.info("alembic: released PostgreSQL advisory lock (%s)", lock_id)
                except Exception as exc:
                    logger.warning("alembic: failed to release advisory lock (%s): %s", lock_id, exc)


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
