"""Native compatibility aliases for catalog-only connector keys.

Many reference-inventory keys duplicate functionality that already exists as a
first-class workflow node or a native connector.  Historically those keys were
registered as :class:`~app.connectors.parity_connectors.ParityConnector`
instances, which made them look like catalog-only integrations requiring an
``endpoint_url``.

This module turns those compatibility keys into real alias connectors.  An
alias is discoverable through the registry (so existing workflows and
credentials keep resolving), but it delegates users to the genuine native
implementation and never performs HTTP work itself.

The aliases are intentionally hidden from user-facing catalogs: the native
node/connector remains the canonical entry.  Internal test-fixture keys are
never aliased.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from app.connectors import (
    ConnectorDefinitionV1,
    ConnectorErrorCode,
    ConnectorLifecycle,
    ConnectorOperationV1,
    ConnectorSDK,
    ConnectorTriggerV1,
    CredentialTypeV1,
    make_connector_error,
)
from app.connectors.naming import (
    CATALOG_ALIAS_TARGETS,
    INTERNAL_CONNECTOR_KEYS,
    humanize_operation_key,
)
from app.nodes.registry import NODE_REGISTRY

if TYPE_CHECKING:
    from app.connectors.registry import ConnectorRegistry

logger = logging.getLogger("flowsmith.native_aliases")

ALIAS_VERSION = "1.0.0"
_IMPLEMENTATION_KIND = "native_alias"


def _inventory_connector_keys() -> frozenset[str]:
    """Return the reference-inventory connector keys.

    Imported lazily from the parity module so this module can be imported
    while ``app.connectors`` is still initialising.
    """
    try:
        from app.connectors.parity_connectors import _load_inventory_items

        return frozenset(
            str(item.get("integration_id", "")).strip()
            for item in _load_inventory_items()
            if str(item.get("integration_id", "")).strip()
        )
    except Exception:  # pragma: no cover - defensive: a missing inventory is fine
        logger.warning("Could not load parity inventory for native alias keys.")
        return frozenset()


def _has_same_key_native_connector(connector_key: str) -> bool:
    """Whether a native connector module already owns *connector_key*.

    Node-shadow keys with a same-named native connector (for example
    ``schedule``, ``slack`` and ``webhook``) are already served natively and
    must never be replaced by an alias.
    """
    return (Path(__file__).with_name(f"{connector_key}_connector.py")).is_file()


def _compute_native_alias_keys() -> frozenset[str]:
    node_shadows = {
        key
        for key in _inventory_connector_keys() & set(NODE_REGISTRY)
        if not _has_same_key_native_connector(key)
    }
    return frozenset(
        (node_shadows | set(CATALOG_ALIAS_TARGETS)) - INTERNAL_CONNECTOR_KEYS
    )


NATIVE_ALIAS_KEYS: set[str] = set(_compute_native_alias_keys())


def _ensure_native_registries_loaded() -> frozenset[str]:
    """Load built-in nodes and recompute alias keys after import cycles settle.

    ``app.connectors`` can be imported before ``app.nodes.registry`` finishes
    its built-in node registration.  The initial module-level computation then
    sees only a partial node registry.  Re-running here is idempotent and
    ensures the alias set covers every node shadow.
    """
    from app.nodes.registry import _load_builtin_nodes

    _load_builtin_nodes()
    global NATIVE_ALIAS_KEYS
    NATIVE_ALIAS_KEYS.clear()
    NATIVE_ALIAS_KEYS.update(_compute_native_alias_keys())
    return frozenset(NATIVE_ALIAS_KEYS)


def native_alias_target(key: str) -> str | None:
    """Return the native target for a compatibility *key*, or ``None``.

    Node shadows target themselves.  Catalog aliases use their declared target.
    Internal fixture keys are never aliased.
    """
    if not key or key in INTERNAL_CONNECTOR_KEYS:
        return None
    if key not in NATIVE_ALIAS_KEYS:
        return None
    return CATALOG_ALIAS_TARGETS.get(key, key)


@dataclass(frozen=True)
class _NativeTarget:
    key: str
    kind: str  # "node" | "connector"
    display_name: str
    category: str
    version: str
    description: str
    icon: str | None
    credential_types: dict[str, CredentialTypeV1]
    operations: dict[str, ConnectorOperationV1]
    triggers: dict[str, ConnectorTriggerV1]


def _sanitize_schema(value: Any) -> Any:
    """Recursively drop ``endpoint_url`` and scrub the literal from text."""
    if isinstance(value, dict):
        return {
            key: _sanitize_schema(item)
            for key, item in value.items()
            if key != "endpoint_url"
        }
    if isinstance(value, list):
        return [_sanitize_schema(item) for item in value]
    if isinstance(value, str):
        return value.replace("endpoint_url", "endpoint URL")
    return value


def _operation_idempotency(value: Any) -> str:
    if value == "non-idempotent":
        value = "non_idempotent"
    allowed = {
        "idempotent",
        "conditionally_idempotent",
        "non_idempotent",
        "unknown",
    }
    return value if value in allowed else "unknown"


def _node_operation_schema(node: type, operation_key: str, meta: dict[str, Any]) -> dict[str, Any]:
    raw = node.parameters_schema.model_json_schema()
    properties = raw.get("properties") or {}
    selected = meta.get("properties") or list(properties)
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            name: properties[name] for name in selected if name in properties
        },
    }
    required = [name for name in (meta.get("required") or []) if name in schema["properties"]]
    if required:
        schema["required"] = required
    return _sanitize_schema(schema)


def _build_node_operations(
    alias_key: str,
    node: type,
    credential_key: str | None,
    alias_version: str,
) -> dict[str, ConnectorOperationV1]:
    operations: dict[str, ConnectorOperationV1] = {}
    declared = getattr(node, "operations", {}) or {}

    for operation_key, meta in declared.items():
        if not isinstance(meta, dict):
            continue
        display = meta.get("display_name") or humanize_operation_key(operation_key)
        operations[operation_key] = ConnectorOperationV1(
            connector_key=alias_key,
            connector_version=alias_version,
            operation_key=operation_key,
            operation_version=ALIAS_VERSION,
            display_name=display,
            description=meta.get("description")
            or f"Run the native {node.display_name} node operation '{display}'.",
            input_schema=_node_operation_schema(node, operation_key, meta),
            output_schema=_sanitize_schema(meta.get("output_preview") or {"type": "object", "properties": {}}),
            credential_require=credential_key,
            retryable=bool(meta.get("retryable", False)),
            idempotency=_operation_idempotency(meta.get("idempotency")),
            node_types=[alias_key],
        )

    if not operations:
        operations["execute"] = ConnectorOperationV1(
            connector_key=alias_key,
            connector_version=alias_version,
            operation_key="execute",
            operation_version=ALIAS_VERSION,
            display_name="Execute",
            description=f"Run the native {node.display_name} node.",
            input_schema=_sanitize_schema(node.parameters_schema.model_json_schema()),
            output_schema={"type": "object", "properties": {}},
            credential_require=credential_key,
            retryable=False,
            idempotency=_operation_idempotency(getattr(node, "idempotency", None)),
            node_types=[alias_key],
        )
    return operations


def _find_credential_type(
    registry: "ConnectorRegistry | None",
    type_key: str,
) -> CredentialTypeV1 | None:
    """Find a native definition for *type_key* so schemas stay compatible."""
    if registry is None:
        return None
    for definition in registry.list_definitions():
        if definition.metadata.get("implementation") == _IMPLEMENTATION_KIND:
            continue
        credential = definition.credential_types.get(type_key)
        if credential is not None:
            cloned = credential.model_copy(deep=True)
            cloned.validation_schema = _sanitize_schema(cloned.validation_schema)
            return cloned
    return None


def _node_credential_types(
    node: type,
    registry: "ConnectorRegistry | None",
) -> dict[str, CredentialTypeV1]:
    credential_types: dict[str, CredentialTypeV1] = {}
    for type_key in getattr(node, "credential_types", []) or []:
        existing = _find_credential_type(registry, type_key)
        if existing is not None:
            credential_types[type_key] = existing
            continue
        credential_types[type_key] = CredentialTypeV1(
            type_key=type_key,
            display_name=f"{node.display_name or node.node_type} Credentials",
            description=(
                f"Credential type declared by the native node '{node.node_type}'."
            ),
            secret_fields=["api_key", "access_token", "password"],
            validation_schema={
                "type": "object",
                "properties": {"api_key": {"type": "string", "title": "API Key"}},
            },
            encryption_required=True,
        )
    return credential_types


def _connector_target(
    target_key: str,
    registry: "ConnectorRegistry",
) -> _NativeTarget | None:
    connector = registry.get(target_key)
    definition = registry.get_definition(target_key)
    if connector is None or definition is None:
        return None
    from app.connectors.parity_connectors import ParityConnector

    if isinstance(connector, ParityConnector):
        return None
    if definition.metadata.get("implementation") == _IMPLEMENTATION_KIND:
        return None

    operations: dict[str, ConnectorOperationV1] = {}
    for operation_key, operation in definition.operations.items():
        operations[operation_key] = operation.model_copy(
            update={
                "connector_key": target_key,
                "connector_version": definition.connector_version,
                "node_types": [target_key],
                "input_schema": _sanitize_schema(operation.input_schema),
                "output_schema": _sanitize_schema(operation.output_schema),
            }
        )

    triggers: dict[str, ConnectorTriggerV1] = {}
    for trigger_key, trigger in definition.triggers.items():
        triggers[trigger_key] = trigger.model_copy(
            update={
                "connector_key": target_key,
                "connector_version": definition.connector_version,
                "node_types": [target_key],
                "configuration_schema": _sanitize_schema(trigger.configuration_schema),
            }
        )

    credentials = {
        type_key: credential.model_copy(deep=True)
        for type_key, credential in definition.credential_types.items()
    }
    for credential in credentials.values():
        credential.validation_schema = _sanitize_schema(credential.validation_schema)

    return _NativeTarget(
        key=target_key,
        kind="connector",
        display_name=definition.display_name,
        category=definition.category,
        version=definition.connector_version,
        description=definition.description,
        icon=definition.icon,
        credential_types=credentials,
        operations=operations,
        triggers=triggers,
    )


def _node_target(
    target_key: str,
    registry: "ConnectorRegistry | None",
) -> _NativeTarget | None:
    node = NODE_REGISTRY.get(target_key)
    if node is None:
        return None
    credentials = _node_credential_types(node, registry)
    credential_key = next(iter(credentials), None)
    return _NativeTarget(
        key=target_key,
        kind="node",
        display_name=node.display_name or node.node_type,
        category=node.category or "Actions",
        version=ALIAS_VERSION,
        description=node.description or f"Native workflow node '{node.node_type}'.",
        icon=node.icon,
        credential_types=credentials,
        operations=_build_node_operations(
            alias_key=target_key,
            node=node,
            credential_key=credential_key,
            alias_version=ALIAS_VERSION,
        ),
        triggers={},
    )


def _resolve_native_target(
    target_key: str,
    registry: "ConnectorRegistry",
) -> _NativeTarget | None:
    node_target = _node_target(target_key, registry)
    if node_target is not None:
        return node_target
    return _connector_target(target_key, registry)


class NativeAliasConnector(ConnectorSDK):
    """Compatibility connector that forwards callers to a native target."""

    implementation_kind = _IMPLEMENTATION_KIND
    requires_endpoint = False

    def __init__(
        self,
        connector_id: str,
        display_name: str,
        *,
        native_target: str,
        native_target_kind: str,
        category: str = "api",
        description: str = "",
        version: str = ALIAS_VERSION,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            connector_id=connector_id,
            display_name=display_name,
            description=description
            or (
                f"Compatibility alias for native {native_target_kind} "
                f"'{native_target}'. Use the native implementation directly."
            ),
        )
        self.version = version
        self.category = category
        self.native_target = native_target
        self.native_target_kind = native_target_kind
        self.status = "initialized"
        self._metadata = dict(metadata or {})

    @property
    def node_types(self) -> list[str]:
        # Never claim the native target's node type: the alias must not be
        # selected as the executor for the genuine node.
        return [self.connector_id]

    async def connect(self, config: dict[str, Any]) -> bool:
        self.status = "connected"
        return True

    async def test_connection(self, creds: dict[str, Any]) -> dict[str, Any]:
        return {
            "ok": True,
            "message": (
                f"{self.display_name} is a native compatibility alias for "
                f"{self.native_target_kind} '{self.native_target}'. "
                "No endpoint is required; configure credentials on the native target."
            ),
            "native_target": self.native_target,
            "native_target_kind": self.native_target_kind,
        }

    async def op_execute(
        self,
        operation: str,
        payload: dict[str, Any],
        context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        raise make_connector_error(
            ConnectorErrorCode.INVALID_OPERATION,
            (
                f"Connector '{self.connector_id}' is a native compatibility alias "
                f"for {self.native_target_kind} '{self.native_target}' and cannot "
                f"execute operation '{operation or 'execute'}'. Use the native "
                f"{self.native_target_kind} '{self.native_target}' directly."
            ),
            retryable=False,
        )


def _build_alias_definition(
    alias_key: str,
    alias_connector_id: str,
    target: _NativeTarget,
) -> ConnectorDefinitionV1:
    metadata = {
        "implementation": _IMPLEMENTATION_KIND,
        "implementation_kind": _IMPLEMENTATION_KIND,
        "native_target": target.key,
        "native_target_kind": target.kind,
        "native_target_version": target.version,
        "delegates_to": target.key,
        "alias_of": target.key,
        "requires_endpoint": False,
        "catalog_hidden": True,
    }
    return ConnectorDefinitionV1(
        connector_key=alias_key,
        display_name=target.display_name,
        description=(
            f"Compatibility alias for native {target.kind} '{target.key}'. "
            "Operations must run through the native implementation."
        ),
        category=target.category,
        connector_version=target.version,
        lifecycle_status=ConnectorLifecycle.STABLE.value,
        operations={
            key: operation.model_copy(
                update={
                    "connector_key": alias_connector_id,
                    "connector_version": target.version,
                    "node_types": [alias_connector_id],
                }
            )
            for key, operation in target.operations.items()
        },
        triggers={
            key: trigger.model_copy(
                update={
                    "connector_key": alias_connector_id,
                    "connector_version": target.version,
                    "node_types": [alias_connector_id],
                }
            )
            for key, trigger in target.triggers.items()
        },
        credential_types=target.credential_types,
        metadata=metadata,
        icon=target.icon,
    )


def build_native_alias_connectors(
    registry: "ConnectorRegistry | None" = None,
) -> list[tuple[NativeAliasConnector, ConnectorDefinitionV1]]:
    """Build ``(connector, definition)`` pairs for every native alias key.

    *registry* must contain the native built-in connectors (call
    :func:`app.connectors.register_builtin_connectors` first).  Node targets
    only need :data:`NODE_REGISTRY`.
    """
    if registry is None:
        from app.connectors import get_registry

        registry = get_registry()

    _ensure_native_registries_loaded()
    pairs: list[tuple[NativeAliasConnector, ConnectorDefinitionV1]] = []
    for alias_key in sorted(NATIVE_ALIAS_KEYS):
        target_key = native_alias_target(alias_key)
        if target_key is None:  # pragma: no cover - NATIVE_ALIAS_KEYS excludes internals
            continue
        target = _resolve_native_target(target_key, registry)
        if target is None:
            logger.warning(
                "Native alias %s skipped: target '%s' is not a native node/connector.",
                alias_key,
                target_key,
            )
            continue

        definition = _build_alias_definition(alias_key, alias_key, target)
        connector = NativeAliasConnector(
            connector_id=alias_key,
            display_name=definition.display_name,
            native_target=target.key,
            native_target_kind=target.kind,
            category=definition.category,
            description=definition.description,
            version=definition.connector_version,
            metadata=definition.metadata,
        )
        pairs.append((connector, definition))
    return pairs


def register_native_alias_connectors(
    registry: "ConnectorRegistry | None" = None,
) -> int:
    """Register/replace native alias connectors, returning the count.

    Catalog-only parity entries at alias keys are removed first.  Genuine
    native implementations are never replaced.  Internal fixture keys are not
    touched.
    """
    if registry is None:
        from app.connectors import get_registry

        registry = get_registry()

    from app.connectors.parity_connectors import ParityConnector

    count = 0
    for connector, definition in build_native_alias_connectors(registry):
        existing = registry.get(definition.connector_key)
        if existing is not None:
            # Never replace a genuine native implementation with an alias.
            if not isinstance(existing, ParityConnector):
                continue
            registry.unregister(definition.connector_key)
        registry.register(connector, definition, allow_idempotent=True)
        count += 1
    logger.info("Registered %d native alias connectors.", count)
    return count


__all__ = [
    "NATIVE_ALIAS_KEYS",
    "NativeAliasConnector",
    "build_native_alias_connectors",
    "native_alias_target",
    "register_native_alias_connectors",
]
