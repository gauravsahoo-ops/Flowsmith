"""Backup & restore utility (pg_dump/psql) — Phase 33 DR foundation.

Transport modes for the Postgres client binaries:

- ``local``  — binaries on PATH (native installs / CI containers).
- ``docker`` — ``docker exec`` into the database container (the common
  dev/single-host deployment: the server runs in Docker, so do the
  clients). Auto-selected when local binaries are missing and Docker
  is reachable.

Both backup and restore STREAM (never load a dump fully into memory):
pg_dump stdout is compressed chunk-wise into ``.sql.gz``; restores are
decompressed chunk-wise into psql's stdin. No shell is ever spawned
(Phase 23/38 audit fix).

Everything is parameterizable by DSN/output dir so the disaster-recovery
drill can run against scratch databases without touching production.
"""

from __future__ import annotations

import gzip
import logging
import os
import re
import shutil
import subprocess
import tempfile
import urllib.parse
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from app.config import get_settings

logger = logging.getLogger(__name__)

BACKUP_DIR = Path(os.getenv("MAT_BACKUP_DIR", "backups"))
_CHUNK = 1 << 20  # 1 MiB


def _default_dsn() -> str:
    """Use the live engine URL so tests/backups target the active database."""
    try:
        from app.db import get_engine

        return str(get_engine().url.render_as_string(hide_password=False))
    except Exception:
        return get_settings().database_url


def _get_pg_env(dsn: str | None = None) -> dict[str, str]:
    """Environment for local-mode clients, parsed from the DSN."""
    target = dsn or _default_dsn()
    env = os.environ.copy()
    if "postgresql" in target:
        parsed = urllib.parse.urlparse(target)
        env["PGHOST"] = parsed.hostname or "localhost"
        env["PGPORT"] = str(parsed.port or 5432)
        env["PGUSER"] = parsed.username or ""
        env["PGPASSWORD"] = parsed.password or ""
        env["PGDATABASE"] = parsed.path.lstrip("/") or "automate"
    return env


def _dsn_parts(dsn: str | None = None) -> dict[str, str]:
    target = dsn or _default_dsn()
    parsed = urllib.parse.urlparse(target)
    return {
        "host": parsed.hostname or "localhost",
        "port": str(parsed.port or 5432),
        "user": urllib.parse.unquote(parsed.username or ""),
        "password": urllib.parse.unquote(parsed.password or ""),
        "dbname": parsed.path.lstrip("/") or "automate",
    }


def _local_client_available(binary: str) -> bool:
    return shutil.which(binary) is not None


def _docker_available() -> bool:
    if shutil.which("docker") is None:
        return False
    probe = subprocess.run(
        ["docker", "info"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        timeout=15,
    )
    return probe.returncode == 0


def _base_cmd(tool: str, dsn: str | None, *, stdin: bool = False) -> tuple[list[str], dict[str, str]]:
    """Command prefix + env for one pg tool invocation.

    Returns (argv_prefix, extra_env). ``stdin`` adds ``docker exec -i``
    so psql can read the dump from the host.
    """
    settings = get_settings()
    mode = getattr(settings, "pg_client_mode", "auto")
    parts = _dsn_parts(dsn)
    if mode == "auto":
        mode = "local" if _local_client_available(tool) else "docker"
    # In docker mode the client runs inside the container, so use the
    # container-side PostgreSQL port rather than a host-mapped port.
    port = str(parts["port"])
    if mode == "docker":
        port = str(getattr(settings, "pg_docker_port", 5432) or 5432)
    pg_args = [
        "-h", parts["host"] if mode != "docker" else "localhost",
        "-p", port,
        "-U", parts["user"] or "postgres",
    ]
    env: dict[str, str] = {"PGPASSWORD": parts["password"]}

    if mode == "local":
        return [tool, *pg_args], {**os.environ, **env}

    if mode == "docker":
        container = getattr(settings, "pg_docker_container", "") or "mat-postgres"
        prefix = ["docker", "exec"]
        if stdin:
            prefix.append("-i")
        docker_env = dict(os.environ)
        if parts["password"]:
            # Valueless -e takes PGPASSWORD from *our* env (forwarded to the
            # container); putting the value on argv would expose it via `ps`.
            prefix += ["-e", "PGPASSWORD"]
            docker_env["PGPASSWORD"] = parts["password"]
        return [*prefix, container, tool, *pg_args], docker_env

    raise RuntimeError(f"Unknown pg_client_mode '{mode}' (auto|local|docker).")


def _db_name(dsn: str | None) -> str:
    return _dsn_parts(dsn)["dbname"]


# ----------------------------------------------------------------------
# create / restore / prune
# ----------------------------------------------------------------------

def create_backup(
    name: str | None = None,
    *,
    dsn: str | None = None,
    out_dir: str | Path | None = None,
) -> Path:
    """Dump the database into ``<out_dir>/<name>.sql.gz`` (streamed).

    Returns the path to the backup file. Raises RuntimeError when
    pg_dump fails; FileNotFoundError when no client transport exists.
    """
    directory = Path(out_dir) if out_dir else BACKUP_DIR
    directory.mkdir(parents=True, exist_ok=True)
    if name is None:
        name = f"backup_{datetime.now(UTC).strftime('%Y%m%d_%H%M%S_%f')}"
    # `name` becomes the filename directly and MCP callers can pass
    # arbitrary text: enforce one safe path segment (no traversal).
    if not (
        1 <= len(name) <= 64
        and name[0].isalnum()
        and all(c.isalnum() or c in "._-" for c in name)
    ):
        raise ValueError(
            "Invalid backup name: use 1-64 characters starting with a "
            "letter or digit (letters, digits, '.', '_', '-')."
        )

    filepath = directory / f"{name}.sql.gz"
    dbname = _db_name(dsn)
    base, env = _base_cmd("pg_dump", dsn)
    cmd = [*base, "-d", dbname, "--no-owner", "--no-privileges"]

    logger.info("Creating backup '%s' of database '%s'", filepath, dbname)
    # Keep the last complete dump visible while building its replacement.
    # A sibling temporary file makes publication atomic on the same volume.
    with tempfile.NamedTemporaryFile(dir=directory, suffix=".partial", delete=False) as scratch:
        partial = Path(scratch.name)
        try:
            with tempfile.TemporaryFile() as errors:
                with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=errors, env=env) as proc:
                    assert proc.stdout is not None
                    try:
                        with gzip.GzipFile(fileobj=scratch, mode="wb", filename="") as gz:
                            shutil.copyfileobj(proc.stdout, gz, _CHUNK)
                        code = proc.wait(timeout=300)
                    except BaseException:
                        proc.kill()
                        raise
                if code:
                    errors.seek(max(0, errors.tell() - 2000))
                    detail = errors.read().decode(errors="replace")
                    raise RuntimeError(f"pg_dump failed ({code}): {detail[-500:]}")
            scratch.close()
            os.replace(partial, filepath)
        finally:
            scratch.close()
            partial.unlink(missing_ok=True)

    size_mb = filepath.stat().st_size / (1024 * 1024)
    logger.info("Backup created: %s (%.2f MB)", filepath, size_mb)
    return filepath


def restore_backup(
    filepath: str | Path, *, dsn: str | None = None, fresh: bool = False
) -> bool:
    """Restore a ``.sql``/``.sql.gz`` dump into the target database.

    Streams the (decompressed) dump into psql's stdin. Never spawns a
    shell (Phase 23/38). Returns True on success.

    With ``fresh=True`` the target public schema is replaced. FlowSmith
    dumps are restored in one transaction, committed only after the full
    input has been read and psql has accepted every statement.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        raise FileNotFoundError(f"Backup file not found: {filepath}")

    logger.info("Restoring backup from: %s", filepath)
    dbname = _db_name(dsn)
    base, env = _base_cmd("psql", dsn, stdin=True)
    cmd = [*base, "-X", "-d", dbname, "-q", "-v", "ON_ERROR_STOP=1"]

    opener = gzip.open if filepath.suffix == ".gz" else open
    with opener(filepath, "rb") as dump, tempfile.TemporaryFile() as errors:
        # pg_dump 17+ emits this prologue even for older source databases.
        # Make just its timeout setting conditional on server support.
        header = dump.read(8192)
        header = re.sub(
            rb"\A(--\r?\n-- PostgreSQL database dump\r?\n--\r?\n"
            rb"(?:--[^\r\n]*\r?\n|\\restrict [A-Za-z0-9]+\r?\n|\r?\n)*"
            rb"SET statement_timeout = 0;\r?\nSET lock_timeout = 0;\r?\n"
            rb"SET idle_in_transaction_session_timeout = 0;\r?\n)SET transaction_timeout = 0;",
            rb"\1SELECT pg_catalog.set_config('transaction_timeout', '0', false) "
            rb"WHERE pg_catalog.current_setting('transaction_timeout', true) IS NOT NULL;",
            header, count=1,
        )
        if not header.strip():
            raise ValueError("Cannot restore an empty backup.")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, env=env)
        assert proc.stdin is not None
        try:
            proc.stdin.write(b"BEGIN;\n")
            if fresh:
                proc.stdin.write(b"DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;\n")
            proc.stdin.write(header)
            shutil.copyfileobj(dump, proc.stdin, _CHUNK)
            # Do not send COMMIT if the stream is truncated or fails its gzip CRC.
            proc.stdin.write(b"\nCOMMIT;\n")
            proc.stdin.close()
            code = proc.wait(timeout=600)
        except BrokenPipeError:
            # psql may already have exited on a SQL error while we were writing.
            code = proc.wait(timeout=600)
            if not code:
                raise
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            try:
                proc.stdin.close()
            except BrokenPipeError:
                pass
        if code:
            errors.seek(max(0, errors.tell() - 2000))
            detail = errors.read().decode(errors="replace")
            raise RuntimeError(f"Restore failed ({code}): {detail[-500:]}")

    logger.info("Backup restored successfully into '%s'.", dbname)
    return True


def list_backups(out_dir: str | Path | None = None) -> list[dict[str, Any]]:
    directory = Path(out_dir) if out_dir else BACKUP_DIR
    if not directory.exists():
        return []
    backups = []
    for f in sorted(directory.glob("*.sql*"), reverse=True):
        stat = f.stat()
        backups.append({
            "name": f.stem.replace(".sql", ""),
            "filename": f.name,
            "size_mb": round(stat.st_size / (1024 * 1024), 2),
            "created_at": datetime.fromtimestamp(stat.st_mtime, UTC).isoformat(),
        })
    return backups


def prune_backups(keep_days: int = 14, out_dir: str | Path | None = None) -> int:
    """Delete backup files older than the retention window; returns count."""
    directory = Path(out_dir) if out_dir else BACKUP_DIR
    if not directory.exists():
        return 0
    cutoff = datetime.now(UTC) - timedelta(days=keep_days)
    removed = 0
    for f in directory.glob("*.sql*"):
        if datetime.fromtimestamp(f.stat().st_mtime, UTC) < cutoff:
            f.unlink(missing_ok=True)
            removed += 1
    return removed
