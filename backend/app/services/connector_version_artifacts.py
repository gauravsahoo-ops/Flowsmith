"""Persist and restore connector version artifacts.

Generated/imported connectors carry their source bundle, so old versions can
be materialized and executed after a process restart. Built-in connectors keep
their definition snapshot for audit; their old implementation is available only
while the worker that registered it is still running unless the release keeps
the versioned module.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.db import get_session
from app.models import ConnectorPack, ConnectorVersionArtifact

_SAFE_VERSION = re.compile(r"[^A-Za-z0-9_]+")


def _artifact_row(db, connector_key: str, version: str):
    return db.scalar(
        select(ConnectorVersionArtifact).where(
            ConnectorVersionArtifact.connector_key == connector_key,
            ConnectorVersionArtifact.version == version,
        )
    )


def snapshot_connector(
    db,
    connector_key: str,
    version: str,
    definition_json: dict,
    *,
    implementation: str = "builtin",
    source_json: dict | None = None,
) -> None:
    row = _artifact_row(db, connector_key, version)
    if row is None:
        row = ConnectorVersionArtifact(
            id=f"cva_{uuid.uuid4().hex[:12]}",
            connector_key=connector_key,
            version=version,
            implementation=implementation,
            definition_json=definition_json,
            source_json=source_json,
        )
        db.add(row)
    else:
        row.definition_json = definition_json
        row.implementation = implementation
        if source_json is not None:
            row.source_json = source_json


def snapshot_active_versions() -> int:
    """Snapshot every active definition (and generated pack source)."""
    from app.connectors import get_registry

    registry = get_registry()
    db = get_session()
    saved = 0
    try:
        existing = {
            (row.connector_key, row.version)
            for row in db.execute(
                select(
                    ConnectorVersionArtifact.connector_key,
                    ConnectorVersionArtifact.version,
                )
            ).all()
        }
        packs = {
            row.connector_key: row
            for row in db.execute(
                select(
                    ConnectorPack.connector_key,
                    ConnectorPack.generated_sources,
                )
            ).all()
        }
        for definition in registry.list_definitions():
            key = definition.connector_key
            version = definition.connector_version
            if (key, version) in existing:
                continue
            pack = packs.get(key)
            source = (
                dict(pack.generated_sources)
                if pack is not None and pack.generated_sources
                else None
            )
            snapshot_connector(
                db,
                key,
                version,
                definition.model_dump(mode="json"),
                implementation="generated" if source else "builtin",
                source_json=source,
            )
            saved += 1
        db.commit()
        return saved
    except Exception:
        db.rollback()
        return 0
    finally:
        db.close()


def snapshot_pack(pack: ConnectorPack) -> None:
    """Persist a generated connector pack version and its source."""
    from app.connectors import get_registry

    definition = get_registry().get_definition(pack.connector_key)
    if definition is None:
        return
    db = get_session()
    try:
        snapshot_connector(
            db,
            pack.connector_key,
            pack.version,
            definition.model_dump(mode="json"),
            implementation="generated",
            source_json=dict(pack.generated_sources or {}),
        )
        db.commit()
    except Exception:
        db.rollback()
    finally:
        db.close()


def _version_dir(key: str, version: str) -> Path:
    safe = _SAFE_VERSION.sub("_", version)
    return (
        Path(__file__).resolve().parent.parent
        / "connectors"
        / "generated"
        / "versions"
        / f"{key}_{safe}"
    )


def _materialize_version(artifact: ConnectorVersionArtifact) -> tuple[Any, Any] | None:
    from app.connectors.openapi_emit import discover_generated_version

    sources = artifact.source_json or {}
    if not isinstance(sources, dict):
        return None
    directory = _version_dir(artifact.connector_key, artifact.version)
    directory.parent.mkdir(parents=True, exist_ok=True)
    (directory.parent / "__init__.py").write_text("", encoding="utf-8")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "__init__.py").write_text("", encoding="utf-8")
    for filename, source in sources.items():
        if isinstance(filename, str) and isinstance(source, str) and filename.endswith(".py") and "/" not in filename and "\\" not in filename:
            if filename.endswith("_connector.py"):
                safe_key = re.escape(artifact.connector_key)
                source = re.sub(
                    rf"from\s+gen_{safe_key}_(provider|definition|connector)\s+import",
                    r"from .gen_" + artifact.connector_key + r"_\1 import",
                    source,
                )
            (directory / filename).write_text(source, encoding="utf-8")
    return discover_generated_version(directory, artifact.connector_key, artifact.version)


def restore_version_artifact(db, connector_key: str, version: str) -> bool:
    """Materialize and register one stored generated version for pinned execution."""
    from app.connectors import get_registry

    row = _artifact_row(db, connector_key, version)
    if row is None or row.implementation != "generated":
        return False
    try:
        loaded = _materialize_version(row)
        if loaded is None:
            return False
        instance, definition = loaded
        get_registry().register_historical(instance, definition, replace=True)
        return True
    except Exception:
        return False


def restore_generated_artifacts() -> int:
    """Materialize and register historical generated connector versions."""
    from app.connectors import get_registry

    db = get_session()
    restored = 0
    try:
        rows = db.scalars(
            select(ConnectorVersionArtifact).where(
                ConnectorVersionArtifact.implementation == "generated"
            )
        ).all()
        registry = get_registry()
        for row in rows:
            try:
                loaded = _materialize_version(row)
                if loaded is None:
                    continue
                instance, definition = loaded
                registry.register_historical(instance, definition, replace=True)
                restored += 1
            except Exception:
                continue
        return restored
    finally:
        db.close()
