"""Native Firebase connectors for catalog conversion batch 33.

Both Firebase catalog candidates are converted to genuine native connectors
backed by Google's REST APIs. They share service-account JWT authentication
from :mod:`app.connectors.firebase_native`; this module declares the registry
definitions and the batch builder used by the connector registry.
"""

from __future__ import annotations

from typing import Any, Callable

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorLifecycle,
    ConnectorOperationV1,
    CredentialTypeV1,
)
from app.connectors.firebase_native import (
    DEFAULT_TOKEN_URI,
    FIREBASE_SPECS,
    FIRESTORE_SPEC,
    REALTIME_DATABASE_SPEC,
    FirebaseConnectorBase,
    FirebaseConnectorSpec,
    FirebaseOperation,
    FirestoreConnector,
    RealtimeDatabaseConnector,
)


BATCH33_CATALOG_KEYS = frozenset({
    "google_firebase_cloud_firestore",
    "google_firebase_realtime_database",
})
BATCH33_KEYS = BATCH33_CATALOG_KEYS

# Both catalog candidates are implemented natively, so nothing from this
# batch remains catalog-only.
UNSUPPORTED_BATCH33_KEYS: dict[str, str] = {}

# Capabilities deliberately not exposed by these REST connectors. The reasons
# are concrete: these features need a different transport or a broader
# multi-document control plane than a single REST call.
UNSUPPORTED_BATCH33_OPERATIONS: dict[str, dict[str, str]] = {
    "google_firebase_cloud_firestore": {
        "listen": (
            "Firestore realtime listeners use the gRPC Listen streaming API; "
            "they cannot be represented as a request/response connector "
            "operation."
        ),
        "transaction": (
            "Firestore transactions require a begin/read/commit session with "
            "read-your-writes semantics, not independent REST calls."
        ),
        "batch_write": (
            "Atomic multi-document writes require a commit batch contract; "
            "exposing them as one connector operation would hide partial "
            "failure semantics."
        ),
    },
    "google_firebase_realtime_database": {
        "stream": (
            "Realtime Database streaming reads use a long-lived event stream, "
            "not the plain REST snapshot returned by these operations."
        ),
        "transaction": (
            "Realtime Database transactions depend on conditional ETag "
            "updates and a retry loop, which is not exposed here."
        ),
        "rules": (
            "Security Rules management is a Firebase Management API concern, "
            "not a Realtime Database data operation."
        ),
    },
}


VENDOR_SPECS: dict[str, FirebaseConnectorSpec] = dict(FIREBASE_SPECS)

_CONNECTOR_CLASSES: dict[str, Callable[[], FirebaseConnectorBase]] = {
    FIRESTORE_SPEC.key: FirestoreConnector,
    REALTIME_DATABASE_SPEC.key: RealtimeDatabaseConnector,
}


_CREDENTIAL_PROPERTIES: dict[str, dict[str, Any]] = {
    "project_id": {
        "type": "string",
        "title": "Project ID",
        "description": (
            "Google Cloud/Firebase project ID. It is also used as the "
            "Realtime Database host label."
        ),
    },
    "client_email": {
        "type": "string",
        "title": "Client Email",
        "description": "Service-account client_email from the JSON key file.",
    },
    "private_key": {
        "type": "string",
        "title": "Private Key",
        "format": "password",
        "description": (
            "Service-account RSA private key in PEM form. Escaped newlines are "
            "accepted."
        ),
    },
    "token_uri": {
        "type": "string",
        "title": "Token URI",
        "default": DEFAULT_TOKEN_URI,
        "description": (
            "Optional Google OAuth2 token endpoint. Defaults to "
            f"{DEFAULT_TOKEN_URI}."
        ),
    },
    "access_token": {
        "type": "string",
        "title": "Access Token",
        "format": "password",
        "description": (
            "Optional cached OAuth2 access token. When omitted or expired the "
            "connector exchanges a signed service-account assertion."
        ),
    },
    "expires_at": {
        "type": "string",
        "title": "Access Token Expires At",
        "description": (
            "Optional access-token expiry as a Unix timestamp in seconds or "
            "milliseconds."
        ),
    },
}


_PARAMS_PROPERTIES: dict[str, dict[str, Any]] = {
    "path": {
        "type": "string",
        "description": (
            "Path below the API's documents/root. Use '/' for the Realtime "
            "Database root."
        ),
    },
    "document_id": {
        "type": "string",
        "description": "Optional Firestore document ID for create_document.",
    },
    "update_mask": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": (
            "Optional Firestore field mask (comma-separated or list). Defaults "
            "to every top-level field in the request body."
        ),
    },
    "mask": {
        "type": ["string", "array"],
        "items": {"type": "string"},
        "description": "Optional Firestore field mask for reads.",
    },
    "page_size": {"type": "integer"},
    "page_token": {"type": "string"},
    "order_by": {"type": "string"},
    "show_missing": {"type": "boolean"},
    "read_time": {"type": "string"},
    "transaction": {"type": "string"},
    "shallow": {"type": "boolean"},
    "print": {"type": "string"},
    "limit_to_first": {"type": "integer"},
    "limit_to_last": {"type": "integer"},
    "start_at": {"type": ["string", "number"]},
    "end_at": {"type": ["string", "number"]},
    "equal_to": {"type": ["string", "number", "boolean"]},
    "timeout": {"type": "string"},
}


_FIRESTORE_OPTIONAL_PARAMS = (
    "document_id",
    "update_mask",
    "mask",
    "page_size",
    "page_token",
    "order_by",
    "show_missing",
    "read_time",
    "transaction",
)
_REALTIME_OPTIONAL_PARAMS = (
    "shallow",
    "print",
    "order_by",
    "limit_to_first",
    "limit_to_last",
    "start_at",
    "end_at",
    "equal_to",
    "timeout",
)


def _operation_schema(spec: FirebaseConnectorSpec, op: FirebaseOperation) -> dict[str, Any]:
    optional = (
        _FIRESTORE_OPTIONAL_PARAMS
        if spec.key == FIRESTORE_SPEC.key
        else _REALTIME_OPTIONAL_PARAMS
    )
    params_properties: dict[str, Any] = {
        "path": dict(_PARAMS_PROPERTIES["path"])
    }
    for name in optional:
        params_properties[name] = dict(_PARAMS_PROPERTIES[name])
    return {
        "type": "object",
        "properties": {
            "params": {
                "type": "object",
                "properties": params_properties,
                "required": list(dict.fromkeys((*getattr(spec, "extra_required", ()), *op.requires))),
            },
            "body": {
                "type": "object",
                "description": (
                    "Plain JSON fields for write operations. Firestore also "
                    "accepts an already typed {'fields': {...}} document."
                ),
            },
        },
        "required": list(dict.fromkeys((*getattr(spec, "extra_required", ()), *op.requires))),
        "description": op.description,
    }


def _build_definition(spec: FirebaseConnectorSpec) -> ConnectorDefinitionV1:
    operations = {
        key: ConnectorOperationV1(
            connector_key=spec.key,
            connector_version="1.0.0",
            operation_key=key,
            operation_version="1.0.0",
            display_name=op.display_name,
            description=op.description or f"{op.display_name} for {spec.display_name}.",
            input_schema=_operation_schema(spec, op),
            output_schema={"type": "object"},
            credential_require=spec.key,
            retryable=op.retryable,
            idempotency=op.idempotency,
            node_types=[spec.key],
        )
        for key, op in spec.operations.items()
    }
    credential_properties = {
        field: dict(_CREDENTIAL_PROPERTIES[field])
        for field in spec.credential_fields
    }
    return ConnectorDefinitionV1(
        connector_key=spec.key,
        display_name=spec.display_name,
        description=spec.description,
        category=spec.category,
        connector_version="1.0.0",
        lifecycle_status=ConnectorLifecycle.BETA.value,
        operations=operations,
        triggers={},
        credential_types={
            spec.key: CredentialTypeV1(
                type_key=spec.key,
                display_name=f"{spec.display_name} Service Account",
                description=(
                    f"Google service-account credentials for {spec.display_name} "
                    "(RS256 JWT assertion exchanged for an OAuth2 access token)."
                ),
                secret_fields=list(spec.secret_fields),
                validation_schema={
                    "type": "object",
                    "properties": credential_properties,
                    "required": ["project_id"],
                },
                encryption_required=True,
            )
        },
        metadata={
            "implementation": "native",
            "batch": "catalog_conversion_33",
            "protocol": "rest",
            "auth": "google_service_account_jwt",
            "scope": spec.scope,
            "base_url": spec.base_url,
            "unsupported_operations": dict(
                UNSUPPORTED_BATCH33_OPERATIONS.get(spec.key, {})
            ),
        },
    )


def build_batch33_connectors() -> list[tuple[FirebaseConnectorBase, ConnectorDefinitionV1]]:
    """Return native Firebase connector/definition pairs for this batch."""

    pairs: list[tuple[FirebaseConnectorBase, ConnectorDefinitionV1]] = []
    for key, spec in VENDOR_SPECS.items():
        connector_cls = _CONNECTOR_CLASSES[key]
        pairs.append((connector_cls(), _build_definition(spec)))
    return pairs


__all__ = [
    "BATCH33_CATALOG_KEYS",
    "BATCH33_KEYS",
    "UNSUPPORTED_BATCH33_KEYS",
    "UNSUPPORTED_BATCH33_OPERATIONS",
    "VENDOR_SPECS",
    "build_batch33_connectors",
]
