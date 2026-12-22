"""Validate connector release metadata and enforce version-bump governance.

Usage:
    python -m app.scripts.validate_connector_releases [--metadata-dir PATH]

The check is database-free and safe to run in CI on every pull request.
It validates every JSON manifest under ``backend/release/connectors`` and
ensures each connector whose code version differs from the shipped baseline
has a matching, valid release manifest (changelog + compatibility metadata).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[2]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.connectors.versioning.semver import is_valid_semver  # noqa: E402
from app.services.connector_releases import (  # noqa: E402
    ReleaseValidationError,
    normalize_release_metadata,
)


def _default_metadata_dir() -> Path:
    return _BACKEND_ROOT / "release" / "connectors"


def _baseline_path() -> Path:
    return _BACKEND_ROOT / "release" / "connector_baseline_versions.json"


def _load_baseline(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    return {str(k): str(v) for k, v in data.items() if isinstance(v, str)}


def _validate_manifest_file(path: Path, metadata_dir: Path) -> tuple[str, str, list[str]]:
    problems: list[str] = []
    rel = path.relative_to(metadata_dir)
    if len(rel.parts) != 2 or path.suffix != ".json":
        return "", "", [f"{rel.as_posix()}: expected layout <connector_key>/<version>.json"]
    directory_key, filename = rel.parts
    version = filename[:-5]
    if not is_valid_semver(version):
        problems.append(f"{rel.as_posix()}: '{version}' is not a valid MAJOR.MINOR.PATCH version.")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        return directory_key, version, [f"{rel.as_posix()}: invalid JSON: {exc}"]
    if not isinstance(raw, dict):
        return directory_key, version, [f"{rel.as_posix()}: manifest must be a JSON object."]
    key = str(raw.get("connector_key") or directory_key)
    manifest_version = str(raw.get("version") or version)
    if key != directory_key:
        problems.append(
            f"{rel.as_posix()}: connector_key '{key}' does not match directory '{directory_key}'."
        )
    if manifest_version != version:
        problems.append(
            f"{rel.as_posix()}: version '{manifest_version}' does not match filename '{version}'."
        )
    payload = {k: v for k, v in raw.items() if k not in ("connector_key", "version")}
    try:
        normalized = normalize_release_metadata(payload)
    except ReleaseValidationError as exc:
        problems.append(f"{rel.as_posix()}: {exc}")
        return key, manifest_version, problems
    if not normalized["summary"]:
        problems.append(f"{rel.as_posix()}: 'summary' is required.")
    if not normalized["changelog"]:
        problems.append(f"{rel.as_posix()}: 'changelog' is required.")
    if not is_valid_semver(normalized["release_date"].strftime("%Y.%m.%d")):
        pass
    return key, manifest_version, problems


def validate(metadata_dir: Path, baseline_path: Path | None = None) -> list[str]:
    problems: list[str] = []
    manifests: dict[str, set[str]] = {}
    if metadata_dir.is_dir():
        for path in sorted(metadata_dir.glob("*/*.json")):
            key, version, file_problems = _validate_manifest_file(path, metadata_dir)
            problems.extend(file_problems)
            if key and version:
                manifests.setdefault(key, set()).add(version)

    from app.connectors import ensure_builtin_connectors, get_registry

    ensure_builtin_connectors()
    registry = get_registry()
    baseline = _load_baseline(baseline_path or _baseline_path())
    known_keys = set()
    for definition in registry.list_definitions():
        key = definition.connector_key
        known_keys.add(key)
        version = definition.connector_version
        if version in manifests.get(key, set()):
            continue
        if baseline.get(key) == version:
            continue
        problems.append(
            f"Connector '{key}' is at code version {version} but has no release manifest at "
            f"{metadata_dir / key / f'{version}.json'} (and it is not the shipped baseline). "
            "Add release metadata (changelog, compatibility, migrations) or restore the baseline version."
        )
    for key in sorted(set(manifests) - known_keys):
        problems.append(
            f"Release metadata exists for unknown connector '{key}' (no registered definition)."
        )
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Validate connector release metadata.")
    parser.add_argument("--metadata-dir", default=str(_default_metadata_dir()))
    parser.add_argument("--baseline", default=str(_baseline_path()))
    args = parser.parse_args()
    metadata_dir = Path(args.metadata_dir)
    problems = validate(metadata_dir, Path(args.baseline))
    if problems:
        print(f"Connector release validation failed ({len(problems)} problem(s)):")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("Connector release metadata OK.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
