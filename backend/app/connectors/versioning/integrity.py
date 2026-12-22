"""Integrity digests and optional Ed25519 signatures for connector releases."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from app.services.connector_pack_signing import (
    PackSignatureError,
    parse_trusted_keys,
    verify_manifest_signature,
)


class ReleaseIntegrityError(ValueError):
    """Raised when stored or submitted release content fails integrity checks."""


def canonical_release_content(
    *,
    connector_key: str,
    version: str,
    implementation: str,
    definition_json: dict[str, Any],
    source_json: dict[str, Any] | None,
) -> dict[str, Any]:
    return {
        "connector_key": connector_key,
        "version": version,
        "implementation": implementation,
        "definition_json": definition_json,
        "source_json": source_json,
    }


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")


def compute_content_sha256(
    *,
    connector_key: str,
    version: str,
    implementation: str,
    definition_json: dict[str, Any],
    source_json: dict[str, Any] | None,
) -> str:
    content = canonical_release_content(
        connector_key=connector_key,
        version=version,
        implementation=implementation,
        definition_json=definition_json,
        source_json=source_json,
    )
    return hashlib.sha256(canonical_json_bytes(content)).hexdigest()


def verify_content_sha256(
    *,
    connector_key: str,
    version: str,
    implementation: str,
    definition_json: dict[str, Any],
    source_json: dict[str, Any] | None,
    expected_sha256: str,
) -> None:
    actual = compute_content_sha256(
        connector_key=connector_key,
        version=version,
        implementation=implementation,
        definition_json=definition_json,
        source_json=source_json,
    )
    if not expected_sha256 or actual != expected_sha256:
        raise ReleaseIntegrityError(
            f"Connector release {connector_key}@{version} failed integrity verification."
        )


def verify_release_signature(
    *,
    connector_key: str,
    version: str,
    implementation: str,
    definition_json: dict[str, Any],
    source_json: dict[str, Any] | None,
    content_sha256: str,
    signing_key_id: str | None,
    signature: str | None,
    trusted_keys_raw: str,
    revoked_key_ids: set[str] | frozenset[str] = frozenset(),
    required: bool = False,
) -> str | None:
    """Verify an optional Ed25519 release signature.

    Returns the verified signing key ID, or None when no signature was
    supplied and signatures are not required. Raises ReleaseIntegrityError on
    any verification failure.
    """
    if not signing_key_id and not signature:
        if required:
            raise ReleaseIntegrityError("A signed connector release is required.")
        return None
    if not signing_key_id or not signature:
        raise ReleaseIntegrityError(
            "Connector release signature and signing_key_id must be supplied together."
        )
    if not trusted_keys_raw.strip():
        raise ReleaseIntegrityError(
            "No trusted connector-release signing keys are configured; cannot verify the release signature."
        )
    try:
        trusted_keys = parse_trusted_keys(trusted_keys_raw)
    except PackSignatureError as exc:
        raise ReleaseIntegrityError(f"Invalid connector release trust configuration: {exc}") from exc
    manifest = canonical_release_content(
        connector_key=connector_key,
        version=version,
        implementation=implementation,
        definition_json=definition_json,
        source_json=source_json,
    )
    manifest["content_sha256"] = content_sha256
    manifest["signing_key_id"] = signing_key_id
    manifest["signature"] = signature
    try:
        info = verify_manifest_signature(manifest, trusted_keys, revoked_key_ids)
    except PackSignatureError as exc:
        raise ReleaseIntegrityError(str(exc)) from exc
    return info.key_id
