"""Publish approved connector releases from the deployed code version.

Run by the protected deployment pipeline after the application image has
passed tests/scans and rolled out. A code merge alone never calls this module.
For every registered connector it compares the current code definition +
implementation artifact against the immutable release catalog:

* already-published identical content -> no-op;
* changed content without a version bump -> hard failure (immutability);
* new version -> requires `backend/release/connectors/<key>/<version>.json`
  (unless `--allow-missing-metadata`), then publishes the release and its
  snapshotted implementation bundle/source.

After a new release is published, safe workspace upgrades are queued through
the normal upgrade state machine (see ``connector_auto_updates``). Releases
with breaking changes, incompatible workflows or credential problems are
recorded as blocked and remain visible as a manual update notification.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.audit import log_event  # noqa: E402
from app.connectors import ensure_builtin_connectors, get_registry  # noqa: E402
from app.connectors.versioning.integrity import compute_content_sha256  # noqa: E402
from app.connectors.versioning.semver import require_version  # noqa: E402
from app.db import get_session  # noqa: E402
from app.services.connector_pack_signing import (  # noqa: E402
    sign_manifest,
)
from app.services.connector_releases import (  # noqa: E402
    ReleaseConflictError,
    capture_connector_artifact,
    ensure_baseline_release,
    get_release,
    list_releases,
    publish_release,
)

logger = logging.getLogger("publish_connector_releases")


def _default_metadata_dir() -> Path:
    return _BACKEND_ROOT / "release" / "connectors"


def _load_metadata(metadata_dir: Path, key: str, version: str) -> dict | None:
    path = metadata_dir / key / f"{version}.json"
    if not path.exists():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object.")
    if str(data.get("connector_key") or key) != key:
        raise ValueError(f"{path}: connector_key mismatch.")
    if str(data.get("version") or version) != version:
        raise ValueError(f"{path}: version mismatch.")
    return {k: v for k, v in data.items() if k not in ("connector_key", "version")}


def _sign_release_content(manifest: dict) -> tuple[str | None, str | None]:
    raw_key = (os.environ.get("CONNECTOR_RELEASE_SIGNING_KEY") or "").strip()
    key_id = (os.environ.get("CONNECTOR_RELEASE_SIGNING_KEY_ID") or "").strip()
    if not raw_key or not key_id:
        return None, None
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    try:
        if raw_key.startswith("-----BEGIN"):
            key = serialization.load_pem_private_key(raw_key.encode("utf-8"), password=None)
            if not isinstance(key, Ed25519PrivateKey):
                raise ValueError("signing key is not Ed25519")
        else:
            import base64

            seed = base64.b64decode(raw_key)
            if len(seed) != 32:
                raise ValueError("raw Ed25519 private key must be 32 bytes")
            key = Ed25519PrivateKey.from_private_bytes(seed)
    except Exception as exc:
        raise ValueError(f"CONNECTOR_RELEASE_SIGNING_KEY is invalid: {exc}") from exc
    signed = sign_manifest(manifest, key, key_id)
    return signed.get("signature"), signed.get("signing_key_id")


def _current_artifact(key: str, definition: dict) -> tuple[str, dict | None]:
    registry = get_registry()
    from app.connectors.versioning.diff import parse_definition

    parsed = parse_definition(definition)
    instance = registry.get(key)
    if instance is not None:
        try:
            return capture_connector_artifact(key, parsed, instance)
        except Exception as exc:
            logger.warning("artifact capture failed for %s: %s", key, exc)
    return "builtin", None


def publish_pending(
    db,
    *,
    metadata_dir: Path,
    keys: set[str] | None = None,
    require_metadata: bool = True,
    allow_missing_metadata: bool = False,
    dry_run: bool = False,
) -> dict[str, int]:
    ensure_builtin_connectors()
    registry = get_registry()
    stats = {"published": 0, "unchanged": 0, "baselines": 0, "skipped": 0, "errors": 0}
    for definition in registry.list_definitions():
        key = definition.connector_key
        if keys and key not in keys:
            continue
        version = require_version(definition.connector_version)
        definition_dict = definition.model_dump(mode="json")
        existing_rows = list_releases(db, key)
        if not existing_rows:
            if dry_run:
                stats["baselines"] += 1
                continue
            created = ensure_baseline_release(db, key)
            if created is not None:
                stats["baselines"] += 1
            continue
        current_row = get_release(db, key, version)
        implementation, source_json = _current_artifact(key, definition_dict)
        candidate_sha = compute_content_sha256(
            connector_key=key,
            version=version,
            implementation=implementation,
            definition_json=definition_dict,
            source_json=source_json,
        )
        if current_row is not None:
            if current_row.content_sha256 != candidate_sha:
                print(
                    f"ERROR: {key}@{version} is already published with different content. "
                    "Bump the connector version and add release metadata.",
                    file=sys.stderr,
                )
                stats["errors"] += 1
            else:
                stats["unchanged"] += 1
            continue
        metadata = _load_metadata(metadata_dir, key, version)
        if metadata is None:
            if require_metadata and not allow_missing_metadata:
                print(
                    f"ERROR: missing release metadata for {key}@{version}: expected "
                    f"{metadata_dir / key / f'{version}.json'}",
                    file=sys.stderr,
                )
                stats["errors"] += 1
                continue
            metadata = {
                "summary": "Connector update.",
                "changelog": "Connector implementation updated.",
                "compatibility": {"backward_compatible": True},
            }
        if dry_run:
            print(f"WOULD PUBLISH {key}@{version} ({implementation})")
            stats["published"] += 1
            continue
        signature = signing_key_id = None
        manifest = {
            "connector_key": key,
            "version": version,
            "implementation": implementation,
            "definition_json": definition_dict,
            "source_json": source_json,
            "content_sha256": candidate_sha,
        }
        signature, signing_key_id = _sign_release_content(manifest)
        try:
            row = publish_release(
                db,
                connector_key=key,
                version=version,
                definition_json=definition_dict,
                source_json=source_json,
                implementation=implementation,
                metadata=metadata,
                signature=signature,
                signing_key_id=signing_key_id,
                published_by=None,
                bootstrap=False,
                capture_missing_source=False,
            )
        except ReleaseConflictError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            stats["errors"] += 1
            continue
        # publish_release is idempotent; only count newly created rows.
        if row.content_sha256 == candidate_sha:
            stats["published"] += 1
            print(f"PUBLISHED {key}@{version} sha256={row.content_sha256[:12]}")
            try:
                log_event(
                    db,
                    "connector.release_published",
                    target_type="connector_release",
                    target_id=f"{key}@{version}",
                    detail={
                        "connector_key": key,
                        "version": version,
                        "content_sha256": row.content_sha256,
                        "implementation": row.implementation,
                        "pipeline": True,
                    },
                )
            except Exception:
                logger.exception("audit write failed for %s@%s", key, version)
            try:
                from app.services.connector_auto_updates import propagate_release

                propagate_release(db, key, version, triggered_by=None)
            except Exception:
                logger.exception(
                    "auto-update propagation failed for %s@%s", key, version
                )
                db.rollback()
        else:
            stats["unchanged"] += 1
    return stats


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="Publish approved connector releases.")
    parser.add_argument("--metadata-dir", default=str(_default_metadata_dir()))
    parser.add_argument("--keys", default="", help="Comma-separated connector keys to process.")
    parser.add_argument("--allow-missing-metadata", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    keys = {part.strip() for part in args.keys.split(",") if part.strip()} or None
    db = get_session()
    try:
        stats = publish_pending(
            db,
            metadata_dir=Path(args.metadata_dir),
            keys=keys,
            require_metadata=True,
            allow_missing_metadata=args.allow_missing_metadata,
            dry_run=args.dry_run,
        )
    finally:
        db.close()
    print(json.dumps(stats, sort_keys=True))
    return 1 if stats.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
