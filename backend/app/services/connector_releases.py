"""Connector release catalog: publish, verify, restore and lifecycle state.

Releases are global (platform-wide) immutable records. Publishing a release
never changes existing workspace installations or workflow pins; it only makes
a new version available for users to opt into.
"""

from __future__ import annotations

import logging
import re
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.connectors.versioning.bundle import (
    BundleCaptureError,
    BundleLoadError,
    capture_builtin_bundle,
    is_builtin_bundle,
    load_builtin_bundle,
)
from app.connectors.versioning.diff import as_definition_dict, parse_definition
from app.connectors.versioning.integrity import (
    ReleaseIntegrityError,
    compute_content_sha256,
    verify_content_sha256,
    verify_release_signature,
)
from app.connectors.versioning.semver import require_version
from app.models.connector_lifecycle import (
    RELEASE_STATUS_ACTIVE,
    RELEASE_STATUS_DEPRECATED,
    RELEASE_STATUS_EOL,
    RELEASE_STATUS_YANKED,
    RELEASE_STATUSES,
    ConnectorRelease,
)
from app.models.connector_pack import ConnectorPack

logger = logging.getLogger("connector_releases")

_SAFE_VERSION = re.compile(r"[^A-Za-z0-9_.-]+")
_LOADED_RELEASE_DIGESTS: dict[tuple[str, str], str] = {}
_SUPPORTED_METADATA_KEYS = frozenset(
    {
        "summary",
        "changelog",
        "features",
        "bug_fixes",
        "security_fixes",
        "breaking_changes",
        "compatibility",
        "migrations",
        "deprecation",
        "release_date",
        "metadata",
    }
)


class ReleaseError(ValueError):
    """Base error for release catalog operations."""


class ReleaseConflictError(ReleaseError):
    """Raised when an immutable release already exists with different content."""


class ReleaseValidationError(ReleaseError):
    """Raised when a release payload is invalid."""


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _parse_release_date(value: Any) -> datetime:
    if value in (None, ""):
        return _utcnow()
    if isinstance(value, datetime):
        parsed = value
    else:
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError as exc:
            raise ReleaseValidationError("release_date must be ISO-8601.") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _as_list(value: Any, field: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list):
        raise ReleaseValidationError(f"Release metadata field '{field}' must be a list.")
    return value


def _as_dict(value: Any, field: str) -> dict:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ReleaseValidationError(f"Release metadata field '{field}' must be an object.")
    return value


def normalize_release_metadata(metadata: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(metadata or {})
    unknown = set(raw) - _SUPPORTED_METADATA_KEYS
    if unknown:
        raise ReleaseValidationError(
            "Unknown release metadata field(s): " + ", ".join(sorted(unknown))
        )
    features = _as_list(raw.get("features"), "features")
    bug_fixes = _as_list(raw.get("bug_fixes"), "bug_fixes")
    security_fixes = _as_list(raw.get("security_fixes"), "security_fixes")
    breaking = _as_list(raw.get("breaking_changes"), "breaking_changes")
    migrations = _as_list(raw.get("migrations"), "migrations")
    for index, migration in enumerate(migrations):
        if not isinstance(migration, dict):
            raise ReleaseValidationError(f"migrations[{index}] must be an object.")
        if not isinstance(migration.get("id"), str) or not migration["id"].strip():
            raise ReleaseValidationError(f"migrations[{index}] requires a non-empty 'id'.")
        rules = migration.get("rules", [])
        if not isinstance(rules, list):
            raise ReleaseValidationError(f"migrations[{index}].rules must be a list.")
    for index, change in enumerate(breaking):
        if not isinstance(change, (str, dict)):
            raise ReleaseValidationError(f"breaking_changes[{index}] must be a string or object.")
    return {
        "summary": str(raw.get("summary") or "").strip(),
        "changelog": str(raw.get("changelog") or "").strip(),
        "features": features,
        "bug_fixes": bug_fixes,
        "security_fixes": security_fixes,
        "breaking_changes": breaking,
        "compatibility": _as_dict(raw.get("compatibility"), "compatibility"),
        "migrations": migrations,
        "deprecation": _as_dict(raw.get("deprecation"), "deprecation"),
        "release_date": _parse_release_date(raw.get("release_date")),
        "metadata": _as_dict(raw.get("metadata"), "metadata"),
    }


def _settings():
    from app.config import get_settings

    return get_settings()


def _generated_sources_for(connector_key: str, instance: Any = None) -> dict[str, str] | None:
    """Return generated source files for a generated connector, if any."""
    sources: dict[str, str] = {}
    module = None
    if instance is not None:
        module = sys.modules.get(type(instance).__module__)
        file = getattr(module, "__file__", None) if module is not None else None
        if file:
            directory = Path(file).resolve().parent
            prefix = f"gen_{connector_key}_"
            for suffix in ("provider", "definition", "connector"):
                path = directory / f"{prefix}{suffix}.py"
                if path.exists():
                    sources[path.name] = path.read_text(encoding="utf-8")
            if len(sources) == 3:
                return sources
    directory = Path(__file__).resolve().parent.parent / "connectors" / "generated"
    prefix = f"gen_{connector_key}_"
    for suffix in ("provider", "definition", "connector"):
        path = directory / f"{prefix}{suffix}.py"
        if path.exists():
            sources[path.name] = path.read_text(encoding="utf-8")
    return sources if len(sources) == 3 else None


def capture_connector_artifact(
    connector_key: str,
    definition: Any,
    instance: Any = None,
    *,
    implementation_hint: str | None = None,
) -> tuple[str, dict[str, Any] | None]:
    """Capture the immutable implementation artifact for a connector version.

    Generated connectors keep their three generated source files. Built-in
    connectors are captured as an isolated module bundle so the version can be
    executed after the active code changes.
    """
    from app.connectors import get_registry

    registry = get_registry()
    if instance is None:
        # Capture the active code implementation. Historical versioned
        # instances are never used to produce a new release artifact.
        instance = registry.get(connector_key)

    generated = _generated_sources_for(connector_key, instance)
    if generated is not None:
        return "generated", generated
    if instance is None:
        raise ReleaseValidationError(
            f"Cannot capture connector '{connector_key}': no implementation instance is registered."
        )
    try:
        bundle = capture_builtin_bundle(instance, definition)
    except BundleCaptureError as exc:
        raise ReleaseValidationError(
            f"Cannot capture connector '{connector_key}' implementation: {exc}"
        ) from exc
    if implementation_hint and implementation_hint not in ("builtin", "generated"):
        raise ReleaseValidationError("implementation must be 'builtin' or 'generated'.")
    return "builtin", bundle


def publish_release(
    db: Session,
    *,
    connector_key: str,
    version: str,
    definition_json: dict[str, Any] | None = None,
    source_json: dict[str, Any] | None = None,
    implementation: str = "builtin",
    metadata: dict[str, Any] | None = None,
    signature: str | None = None,
    signing_key_id: str | None = None,
    published_by: int | None = None,
    bootstrap: bool = False,
    capture_missing_source: bool = True,
    verify_signature: bool = True,
) -> ConnectorRelease:
    """Publish an immutable connector release (idempotent for identical input)."""
    from app.connectors import get_registry
    from app.connectors.registry import validate_definition

    key = str(connector_key or "").strip()
    if not key:
        raise ReleaseValidationError("connector_key is required.")
    try:
        ver = require_version(version)
    except ValueError as exc:
        raise ReleaseValidationError(str(exc)) from exc
    registry = get_registry()
    if definition_json is None:
        registry_definition = registry.get_definition(key, ver) or registry.get_definition(key)
        if registry_definition is None:
            raise ReleaseValidationError(f"Connector '{key}' has no registered definition.")
        definition_json = registry_definition.model_dump(mode="json")
    try:
        definition = parse_definition(definition_json)
        validate_definition(definition)
    except Exception as exc:
        raise ReleaseValidationError(f"Invalid connector definition: {exc}") from exc
    if definition.connector_key != key:
        raise ReleaseValidationError(
            f"Definition connector_key '{definition.connector_key}' does not match '{key}'."
        )
    if definition.connector_version != ver:
        raise ReleaseValidationError(
            f"Definition version '{definition.connector_version}' does not match release version '{ver}'."
        )
    definition_dict = as_definition_dict(definition)
    if implementation not in ("builtin", "generated"):
        raise ReleaseValidationError("implementation must be 'builtin' or 'generated'.")
    if capture_missing_source and source_json is None:
        try:
            implementation, source_json = capture_connector_artifact(
                key, definition, implementation_hint=implementation
            )
        except ReleaseValidationError:
            if not bootstrap:
                raise
            # Baseline bootstrap keeps the release visible even when a legacy
            # connector cannot be bundled; it is marked non-executable.
            source_json = None
    normalized = normalize_release_metadata(metadata)
    try:
        content_sha = compute_content_sha256(
            connector_key=key,
            version=ver,
            implementation=implementation,
            definition_json=definition_dict,
            source_json=source_json,
        )
    except Exception as exc:
        raise ReleaseValidationError(f"Release content is not serializable: {exc}") from exc

    settings = _settings()
    signing_key_id_verified: str | None = None
    if verify_signature and not bootstrap:
        require_sig = bool(getattr(settings, "connector_release_require_signature", False))
        trusted_raw = getattr(settings, "connector_release_trusted_keys", "") or ""
        revoked = {
            part.strip()
            for part in (getattr(settings, "connector_release_revoked_keys", "") or "").split(",")
            if part.strip()
        }
        try:
            signing_key_id_verified = verify_release_signature(
                connector_key=key,
                version=ver,
                implementation=implementation,
                definition_json=definition_dict,
                source_json=source_json,
                content_sha256=content_sha,
                signing_key_id=signing_key_id,
                signature=signature,
                trusted_keys_raw=trusted_raw,
                revoked_key_ids=revoked,
                required=require_sig,
            )
        except ReleaseIntegrityError as exc:
            raise ReleaseValidationError(str(exc)) from exc
    elif signature and signing_key_id:
        signing_key_id_verified = signing_key_id

    existing = db.scalar(
        select(ConnectorRelease).where(
            ConnectorRelease.connector_key == key,
            ConnectorRelease.version == ver,
        )
    )
    if existing is not None:
        if existing.content_sha256 != content_sha:
            raise ReleaseConflictError(
                f"Connector release {key}@{ver} is already published and immutable."
            )
        existing_meta = _existing_metadata(existing)
        new_meta = _normalized_metadata_for_compare(normalized)
        if existing_meta != new_meta:
            raise ReleaseConflictError(
                f"Connector release {key}@{ver} metadata differs from the published release."
            )
        return existing

    deprecation = normalized["deprecation"]
    row = ConnectorRelease(
        id=f"rel_{uuid.uuid4().hex[:12]}",
        connector_key=key,
        version=ver,
        implementation=implementation,
        status=RELEASE_STATUS_ACTIVE,
        definition_json=definition_dict,
        source_json=source_json,
        content_sha256=content_sha,
        signature=signature,
        signing_key_id=signing_key_id_verified or signing_key_id,
        summary=normalized["summary"],
        changelog=normalized["changelog"],
        features_json=normalized["features"],
        bug_fixes_json=normalized["bug_fixes"],
        security_fixes_json=normalized["security_fixes"],
        breaking_changes_json=normalized["breaking_changes"],
        compatibility_json=normalized["compatibility"],
        migrations_json=normalized["migrations"],
        deprecation_json=deprecation,
        metadata_json=normalized["metadata"],
        release_date=normalized["release_date"],
        published_by=published_by,
        created_at=_utcnow(),
    )
    if deprecation.get("deprecated_at"):
        row.deprecated_at = _parse_release_date(deprecation["deprecated_at"])
        row.status = RELEASE_STATUS_DEPRECATED
    if deprecation.get("eol_at"):
        parsed_eol = _parse_release_date(deprecation["eol_at"])
        row.eol_at = parsed_eol
        if parsed_eol <= _utcnow():
            row.status = RELEASE_STATUS_EOL
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def _existing_metadata(row: ConnectorRelease) -> dict[str, Any]:
    return {
        "summary": row.summary or "",
        "changelog": row.changelog or "",
        "features": row.features_json or [],
        "bug_fixes": row.bug_fixes_json or [],
        "security_fixes": row.security_fixes_json or [],
        "breaking_changes": row.breaking_changes_json or [],
        "compatibility": row.compatibility_json or {},
        "migrations": row.migrations_json or [],
        "metadata": row.metadata_json or {},
    }


def _normalized_metadata_for_compare(normalized: dict[str, Any]) -> dict[str, Any]:
    return {
        "summary": normalized["summary"],
        "changelog": normalized["changelog"],
        "features": normalized["features"],
        "bug_fixes": normalized["bug_fixes"],
        "security_fixes": normalized["security_fixes"],
        "breaking_changes": normalized["breaking_changes"],
        "compatibility": normalized["compatibility"],
        "migrations": normalized["migrations"],
        "metadata": normalized["metadata"],
    }


def list_releases(
    db: Session, connector_key: str, *, include_all: bool = True
) -> list[ConnectorRelease]:
    # Release history rendering never needs the definition/source bundles.
    # Deferring them keeps list/detail API responses fast and small even for
    # connectors with large generated source snapshots.
    rows = list(
        db.scalars(
            select(ConnectorRelease)
            .options(
                defer(ConnectorRelease.definition_json),
                defer(ConnectorRelease.source_json),
            )
            .where(ConnectorRelease.connector_key == connector_key)
        ).all()
    )
    if not include_all:
        rows = [row for row in rows if row.status != RELEASE_STATUS_YANKED]
    return sorted(rows, key=lambda row: _version_key(row.version), reverse=True)


def _version_key(version: str) -> tuple[int, int, int]:
    try:
        parts = tuple(int(part) for part in str(version).split("."))
        if len(parts) == 3:
            return parts  # type: ignore[return-value]
    except (TypeError, ValueError):
        pass
    return (0, 0, 0)


def get_release(db: Session, connector_key: str, version: str) -> ConnectorRelease | None:
    return db.scalar(
        select(ConnectorRelease).where(
            ConnectorRelease.connector_key == connector_key,
            ConnectorRelease.version == version,
        )
    )


def latest_release(
    db: Session,
    connector_key: str,
    *,
    statuses: tuple[str, ...] | None = (RELEASE_STATUS_ACTIVE,),
) -> ConnectorRelease | None:
    query = (
        select(ConnectorRelease)
        .options(
            defer(ConnectorRelease.definition_json),
            defer(ConnectorRelease.source_json),
        )
        .where(ConnectorRelease.connector_key == connector_key)
    )
    if statuses is not None:
        query = query.where(ConnectorRelease.status.in_(list(statuses)))
    rows = list(db.scalars(query).all())
    if not rows:
        return None
    return max(rows, key=lambda row: _version_key(row.version))


def preferred_release_definition(db: Session, connector_key: str) -> Any:
    """Return the latest published definition (falling back to registry)."""
    from app.connectors import get_registry

    release = latest_release(db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,)) or latest_release(
        db, connector_key, statuses=None
    )
    if release is not None:
        try:
            return parse_definition(release.definition_json)
        except Exception:
            logger.warning("release %s@%s has an invalid definition snapshot", connector_key, release.version)
    return get_registry().get_definition(connector_key)


def published_definition_map(
    db: Session, *, connector_key: str | None = None
) -> dict[str, Any]:
    """Latest published definition per connector (code-only versions excluded).

    Uses a lightweight version/status pass first and only loads/parses release
    definition snapshots that actually override the active code definition.
    This keeps /api/connectors and single-connector discovery endpoints fast
    even with hundreds of connectors and large generated source bundles.
    """
    from app.connectors import get_registry

    query = select(
        ConnectorRelease.connector_key,
        ConnectorRelease.version,
        ConnectorRelease.status,
    )
    if connector_key is not None:
        query = query.where(ConnectorRelease.connector_key == connector_key)
    meta_rows = db.execute(query).all()
    if not meta_rows:
        return {}

    grouped: dict[str, list[tuple[str, str]]] = {}
    for row in meta_rows:
        grouped.setdefault(row.connector_key, []).append((row.version, row.status))

    chosen: dict[str, str] = {}
    for key, items in grouped.items():
        active = [version for version, status in items if status == RELEASE_STATUS_ACTIVE]
        candidates = active or [
            version for version, status in items if status != RELEASE_STATUS_YANKED
        ]
        if not candidates:
            continue
        chosen[key] = max(candidates, key=_version_key)

    registry = get_registry()
    needed: dict[str, str] = {}
    for key, version in chosen.items():
        active_def = registry.get_definition(key)
        if active_def is not None and active_def.connector_version == version:
            # Same immutable version as the shipped code definition; the
            # registry already carries the parsed definition.
            continue
        needed[key] = version
    if not needed:
        return {}

    rows = db.scalars(
        select(ConnectorRelease)
        .options(defer(ConnectorRelease.source_json))
        .where(
            ConnectorRelease.connector_key.in_(list(needed.keys())),
            ConnectorRelease.version.in_(list(set(needed.values()))),
        )
    ).all()
    by_key_version = {(row.connector_key, row.version): row for row in rows}
    result: dict[str, Any] = {}
    for key, version in needed.items():
        row = by_key_version.get((key, version))
        if row is None:
            continue
        try:
            result[key] = parse_definition(row.definition_json)
        except Exception:
            logger.warning("invalid release definition snapshot for %s@%s", key, version)
    return result


def release_integrity_ok(row: ConnectorRelease) -> bool:
    try:
        verify_content_sha256(
            connector_key=row.connector_key,
            version=row.version,
            implementation=row.implementation,
            definition_json=row.definition_json or {},
            source_json=row.source_json,
            expected_sha256=row.content_sha256,
        )
        if row.signature and row.signing_key_id:
            settings = _settings()
            trusted_raw = getattr(settings, "connector_release_trusted_keys", "") or ""
            if trusted_raw.strip():
                verify_release_signature(
                    connector_key=row.connector_key,
                    version=row.version,
                    implementation=row.implementation,
                    definition_json=row.definition_json or {},
                    source_json=row.source_json,
                    content_sha256=row.content_sha256,
                    signing_key_id=row.signing_key_id,
                    signature=row.signature,
                    trusted_keys_raw=trusted_raw,
                    revoked_key_ids={
                        part.strip()
                        for part in (getattr(settings, "connector_release_revoked_keys", "") or "").split(",")
                        if part.strip()
                    },
                    required=False,
                )
        return True
    except ReleaseIntegrityError:
        return False


def _pack_for_connector(db: Session, connector_key: str) -> ConnectorPack | None:
    return db.scalar(select(ConnectorPack).where(ConnectorPack.connector_key == connector_key))


def ensure_baseline_release(
    db: Session, connector_key: str, *, published_by: int | None = None
) -> ConnectorRelease | None:
    """Seed the initial release for a connector that has no release history.

    This is intentionally *not* a generic auto-publish: once a connector has
    any published release, a newer code definition is never registered
    automatically. It only establishes the baseline for connectors that have
    never been released through the lifecycle catalog.
    """
    existing = db.scalar(
        select(ConnectorRelease.id)
        .where(ConnectorRelease.connector_key == connector_key)
        .limit(1)
    )
    if existing is not None:
        return None
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        return None
    instance = registry.get(connector_key)
    pack = _pack_for_connector(db, connector_key)
    implementation = "builtin"
    source_json = None
    if pack is not None and pack.version == definition.connector_version and pack.generated_sources:
        implementation = "generated"
        source_json = dict(pack.generated_sources)
    elif instance is not None:
        try:
            implementation, source_json = capture_connector_artifact(
                connector_key, definition, instance
            )
        except ReleaseValidationError as exc:
            logger.warning("baseline artifact capture failed for %s: %s", connector_key, exc)
            generated = _generated_sources_for(connector_key, instance)
            if generated is not None:
                implementation, source_json = "generated", generated
    metadata = {
        "summary": "Initial baseline release.",
        "changelog": "Initial connector version registered as the baseline release.",
        "features": [],
        "bug_fixes": [],
        "security_fixes": [],
        "breaking_changes": [],
        "compatibility": {"backward_compatible": True, "baseline": True},
        "migrations": [],
        "deprecation": {},
        "metadata": {"bootstrap": True},
    }
    return publish_release(
        db,
        connector_key=connector_key,
        version=definition.connector_version,
        definition_json=definition.model_dump(mode="json"),
        source_json=source_json,
        implementation=implementation,
        metadata=metadata,
        published_by=published_by,
        bootstrap=True,
        capture_missing_source=False,
        verify_signature=False,
    )


def ensure_release_for_definition(
    db: Session, connector_key: str, version: str, *, published_by: int | None = None
) -> ConnectorRelease | None:
    row = get_release(db, connector_key, version)
    if row is not None:
        return row
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    definition = registry.get_definition(connector_key, version)
    if definition is None:
        return None
    instance = registry.get_versioned(connector_key, version)
    implementation = "builtin"
    source_json = None
    if instance is not None:
        try:
            implementation, source_json = capture_connector_artifact(connector_key, definition, instance)
        except ReleaseValidationError as exc:
            logger.warning("artifact capture failed for %s@%s: %s", connector_key, version, exc)
    metadata = {
        "summary": "Imported legacy connector version.",
        "changelog": "Version snapshot registered from an existing workflow pin.",
        "compatibility": {"backward_compatible": True, "legacy_pin": True},
        "metadata": {"legacy_pin": True},
    }
    return publish_release(
        db,
        connector_key=connector_key,
        version=version,
        definition_json=definition.model_dump(mode="json"),
        source_json=source_json,
        implementation=implementation,
        metadata=metadata,
        published_by=published_by,
        bootstrap=True,
        capture_missing_source=False,
        verify_signature=False,
    )


def bootstrap_releases(db: Session, *, published_by: int | None = None) -> int:
    """Seed baseline releases for connectors with no release history."""
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    existing_keys = set(db.scalars(select(ConnectorRelease.connector_key).distinct()).all())
    created = 0
    for definition in registry.list_definitions():
        if definition.connector_key in existing_keys:
            continue
        try:
            if ensure_baseline_release(db, definition.connector_key, published_by=published_by):
                created += 1
        except Exception:
            logger.exception("baseline release bootstrap failed for %s", definition.connector_key)
            db.rollback()
    return created


def restore_release_definitions(db: Session) -> int:
    """Load historical release definitions into the registry at startup.

    Current code-version release rows are already in the registry, so only
    historical versions need integrity verification and parsing. This avoids
    hashing/parsing hundreds of unchanged baseline releases on every startup.
    """
    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    current_versions = {
        definition.connector_key: definition.connector_version
        for definition in registry.list_definitions()
    }
    light_rows = db.execute(
        select(
            ConnectorRelease.id,
            ConnectorRelease.connector_key,
            ConnectorRelease.version,
        ).order_by(ConnectorRelease.created_at)
    ).all()
    historical_ids = [
        row.id
        for row in light_rows
        if current_versions.get(row.connector_key) != row.version
    ]
    if not historical_ids:
        return 0
    rows = db.scalars(
        select(ConnectorRelease)
        .where(ConnectorRelease.id.in_(historical_ids))
        .order_by(ConnectorRelease.created_at)
    ).all()
    loaded = 0
    for row in rows:
        if not release_integrity_ok(row):
            logger.error("skipping connector release %s@%s: integrity check failed", row.connector_key, row.version)
            continue
        try:
            definition = parse_definition(row.definition_json)
        except Exception:
            logger.exception("invalid definition snapshot in release %s@%s", row.connector_key, row.version)
            continue
        try:
            registry.register_definition_snapshot(definition)
            loaded += 1
        except Exception:
            logger.exception("could not register definition snapshot %s@%s", row.connector_key, row.version)
    return loaded


def _materialize_release_sources(row: ConnectorRelease) -> Path:
    safe_key = re.sub(r"[^A-Za-z0-9_]+", "_", row.connector_key)
    safe_ver = re.sub(r"[^A-Za-z0-9]+", "_", row.version)
    directory = (
        Path(__file__).resolve().parent.parent
        / "connectors"
        / "generated"
        / "versions"
        / f"{safe_key}_{safe_ver}"
    )
    directory.parent.mkdir(parents=True, exist_ok=True)
    (directory.parent / "__init__.py").touch(exist_ok=True)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "__init__.py").write_text("", encoding="utf-8")
    for filename, source in (row.source_json or {}).items():
        if (
            isinstance(filename, str)
            and isinstance(source, str)
            and filename.endswith(".py")
            and "/" not in filename
            and "\\" not in filename
        ):
            if filename.endswith("_connector.py"):
                source = re.sub(
                    rf"from\s+gen_{re.escape(row.connector_key)}_(provider|definition|connector)\s+import",
                    r"from .gen_" + row.connector_key + r"_\1 import",
                    source,
                )
            target = directory / filename
            if not target.exists() or target.read_text(encoding="utf-8") != source:
                target.write_text(source, encoding="utf-8")
                stem = Path(filename).stem
                sys.modules.pop(
                    f"app.connectors.generated.versions.{directory.name}.{stem}", None
                )
    sys.modules.pop(f"app.connectors.generated.versions.{directory.name}", None)
    return directory


def load_release_instance(
    db: Session, connector_key: str, version: str, *, allow_unpublished_current: bool = False
) -> bool:
    """Ensure a release's exact implementation instance is available in the registry."""
    from app.connectors import get_registry
    from app.connectors.openapi_emit import discover_generated_version
    from app.connectors.registry import validate_definition

    registry = get_registry()
    row = get_release(db, connector_key, version)
    if row is None:
        return False
    if not release_integrity_ok(row):
        logger.error("refusing to load release %s@%s: integrity check failed", connector_key, version)
        return False
    try:
        definition = parse_definition(row.definition_json)
        validate_definition(definition)
    except Exception:
        logger.exception("release %s@%s has an invalid definition", connector_key, version)
        return False
    active_def = registry.get_definition(connector_key)
    if active_def is not None and active_def.connector_version == version:
        instance = registry.get(connector_key)
        if instance is not None:
            try:
                registry.register_historical(instance, definition, replace=True)
            except Exception:
                pass
            _LOADED_RELEASE_DIGESTS[(connector_key, version)] = row.content_sha256
            return True
    cache_key = (connector_key, version)
    if (
        _LOADED_RELEASE_DIGESTS.get(cache_key) == row.content_sha256
        and registry.get_versioned(connector_key, version) is not None
    ):
        return True
    try:
        if row.implementation == "generated" and isinstance(row.source_json, dict):
            directory = _materialize_release_sources(row)
            loaded = discover_generated_version(directory, connector_key, version)
            if loaded is None:
                return False
            instance, loaded_def = loaded
            if loaded_def.connector_version != version:
                logger.error(
                    "generated release %s@%s materialized wrong version %s",
                    connector_key, version, loaded_def.connector_version,
                )
                return False
            registry.register_historical(instance, definition, replace=True)
            _LOADED_RELEASE_DIGESTS[cache_key] = row.content_sha256
            return True
        if is_builtin_bundle(row.source_json):
            bundle_source: dict[str, Any] = row.source_json if isinstance(row.source_json, dict) else {}
            try:
                instance, _ = load_builtin_bundle(bundle_source, row.definition_json)
            except BundleLoadError:
                logger.exception("could not load builtin bundle for %s@%s", connector_key, version)
                return False
            registry.register_historical(instance, definition, replace=True)
            _LOADED_RELEASE_DIGESTS[cache_key] = row.content_sha256
            return True
    except Exception:
        logger.exception("could not materialize release %s@%s", connector_key, version)
        return False
    return False


def update_release_lifecycle(
    db: Session,
    *,
    connector_key: str,
    version: str,
    status: str | None = None,
    deprecated_at: datetime | str | None = None,
    eol_at: datetime | str | None = None,
    deprecation_message: str | None = None,
    policy: dict[str, Any] | None = None,
    actor_id: int | None = None,
) -> ConnectorRelease:
    row = get_release(db, connector_key, version)
    if row is None:
        raise ReleaseValidationError(f"Connector release {connector_key}@{version} not found.")
    if status is not None and status not in RELEASE_STATUSES:
        raise ReleaseValidationError(
            f"status must be one of: {', '.join(RELEASE_STATUSES)}."
        )
    if status is not None:
        row.status = status
    if deprecated_at not in (None, ""):
        row.deprecated_at = _parse_release_date(deprecated_at)
        if row.status == RELEASE_STATUS_ACTIVE and status is None:
            row.status = RELEASE_STATUS_DEPRECATED
    if eol_at not in (None, ""):
        parsed_eol = _parse_release_date(eol_at)
        row.eol_at = parsed_eol
        if parsed_eol <= _utcnow() and status is None:
            row.status = RELEASE_STATUS_EOL
    if status == RELEASE_STATUS_ACTIVE:
        row.deprecated_at = None
        row.eol_at = None
    if status == RELEASE_STATUS_YANKED:
        row.deprecated_at = row.deprecated_at or _utcnow()
    deprecation = dict(row.deprecation_json or {})
    if status == RELEASE_STATUS_ACTIVE:
        deprecation.pop("deprecated_at", None)
        deprecation.pop("eol_at", None)
        if deprecation_message is None:
            deprecation["message"] = ""
    if deprecation_message is not None:
        deprecation["message"] = deprecation_message
    if policy is not None:
        deprecation["policy"] = policy
    if row.eol_at is not None:
        deprecation["eol_at"] = row.eol_at.isoformat()
    if row.deprecated_at is not None:
        deprecation["deprecated_at"] = row.deprecated_at.isoformat()
    row.deprecation_json = deprecation
    db.commit()
    db.refresh(row)
    return row


def release_to_dict(row: ConnectorRelease, *, include_definition: bool = False, include_source: bool = False) -> dict[str, Any]:
    now = _utcnow()
    deprecation = row.deprecation_json or {}
    eol_at = row.eol_at
    deprecated_at = row.deprecated_at
    payload: dict[str, Any] = {
        "id": row.id,
        "connector_key": row.connector_key,
        "version": row.version,
        "implementation": row.implementation,
        "status": row.status,
        "is_deprecated": row.status == RELEASE_STATUS_DEPRECATED
        or (deprecated_at is not None and row.status != RELEASE_STATUS_ACTIVE and row.status != RELEASE_STATUS_YANKED)
        or bool(deprecated_at and deprecated_at <= now),  # type: ignore[operator]
        "is_end_of_life": row.status == RELEASE_STATUS_EOL or bool(eol_at and eol_at <= now),
        "is_yanked": row.status == RELEASE_STATUS_YANKED,
        "release_date": row.release_date.isoformat() if row.release_date else None,
        "summary": row.summary or "",
        "changelog": row.changelog or "",
        "features": list(row.features_json or []),
        "bug_fixes": list(row.bug_fixes_json or []),
        "security_fixes": list(row.security_fixes_json or []),
        "breaking_changes": list(row.breaking_changes_json or []),
        "compatibility": dict(row.compatibility_json or {}),
        "migrations": list(row.migrations_json or []),
        "deprecation": deprecation,
        "deprecated_at": deprecated_at.isoformat() if deprecated_at else None,
        "eol_at": eol_at.isoformat() if eol_at else None,
        "deprecation_message": deprecation.get("message") or "",
        "metadata": dict(row.metadata_json or {}),
        "content_sha256": row.content_sha256,
        "signing_key_id": row.signing_key_id,
        "is_signed": bool(row.signature),
        "published_by": row.published_by,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "irreversible_actions": [
            m for m in (row.migrations_json or []) if isinstance(m, dict) and not m.get("reversible", True)
        ],
        "external_side_effects": [
            m for m in (row.migrations_json or []) if isinstance(m, dict) and m.get("external_side_effects")
        ],
    }
    if include_definition:
        payload["definition"] = row.definition_json
    if include_source:
        payload["source_kind"] = (
            "builtin_bundle" if is_builtin_bundle(row.source_json) else ("generated_sources" if row.source_json else None)
        )
        payload["has_source"] = bool(row.source_json)
    return payload
