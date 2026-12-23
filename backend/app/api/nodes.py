"""Node catalog endpoints (spec 9): list types, get parameter schema.

Connector-only node types (no built-in node class) are merged into the
catalog so they are draggable and configurable exactly like node-class
types. Their parameters come from a generic connector operation schema.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.connectors import get_registry as _get_connector_registry
from app.connectors.naming import is_hidden_in_catalog
from app.db import get_db
from app.models import GeneratedConnector, User
from app.nodes.registry import NODE_REGISTRY, list_nodes
from app.parameters import ParameterSchemaBuilder

router = APIRouter(prefix="/api/nodes", tags=["nodes"])


def _hidden_node_types(db: Session, user: User) -> set[str]:
    return set(db.scalars(
        select(GeneratedConnector.connector_key).where(
            GeneratedConnector.user_id != user.id
        )
    ).all())


def _connector_operation_enum(connector_key: str) -> list[str]:
    """Operation names advertised for a connector-only node type.

    Derived from the active ConnectorDefinitionV1 in the registry so the
    catalog always matches what discovery reports. Falls back to the
    classic set only when no definition is registered.
    """
    registry = _get_connector_registry()
    if registry.is_initialized():
        definition = registry.get_definition(connector_key)
        if definition is not None and definition.operations:
            return list(definition.operations.keys())
    return ["query", "get", "create", "update", "delete", "list", "describe"]


def _connector_parameters_schema(connector_key: str) -> dict:
    """Parameter schema for a connector-only node type.

    Derived from the active ConnectorDefinitionV1: the operation enum is
    the registered operation set and the remaining properties are the
    union of the operations' input schemas (what op_execute actually
    consumes). Falls back to a generic shape only when no definition is
    registered.
    """
    generic_properties = {
        "operation": {
            "type": "string",
            "enum": _connector_operation_enum(connector_key),
            "title": "Operation",
            "default": "query",
        },
        "soql": {
            "type": "string",
            "title": "SOQL query",
            "default": "SELECT Id, Name FROM Account LIMIT 10",
            "description": "Used by the query operation.",
        },
        "object_name": {
            "type": "string",
            "title": "Object name",
            "default": "Account",
            "description": "Salesforce object API name (get/create/update/delete/describe).",
        },
        "record_id": {"type": "string", "title": "Record Id", "default": "", "description": "Used by get/update/delete."},
        "record": {"type": "object", "title": "Record fields", "default": {}, "description": "Field map for create/update."},
    }
    registry = _get_connector_registry()
    definition = registry.get_definition(connector_key) if registry.is_initialized() else None
    if not definition or not definition.operations:
        return {"type": "object", "properties": generic_properties}

    ops = list(definition.operations.keys())
    properties: dict = {
        "operation": {"type": "string", "enum": ops, "title": "Operation", "default": ops[0]},
    }
    required_names: set[str] = set()
    for op in definition.operations.values():
        input_schema = op.input_schema or {}
        input_properties = input_schema.get("properties") or {}
        required = set(input_schema.get("required") or [])
        # Some generated definitions require `params` but describe the real
        # inputs inside params.properties. Promote those names so they become
        # real controls instead of one opaque required JSON blob.
        nested_params = input_properties.get("params")
        nested_properties = {}
        nested_required: set[str] = set()
        if isinstance(nested_params, dict):
            nested_properties = nested_params.get("properties") or {}
            nested_required = set(nested_params.get("required") or [])
            if nested_required:
                required = (required - {"params"}) | nested_required
        required_names.update(name for name in required if name)
        for name, prop in input_properties.items():
            if name == "operation" or name in properties:
                continue
            properties[name] = prop
        for name, prop in nested_properties.items():
            if name == "operation" or name in properties:
                continue
            properties[name] = prop
        # Generic REST definitions declare path/body identifiers as required
        # without listing them in `properties`. Without this promotion those
        # fields never reach the configuration panel, so the user cannot fill
        # them even though the operation refuses to run without them.
        for name in required:
            if not name or name == "operation" or name in properties:
                continue
            label = name.replace("_", " ").title()
            properties[name] = {
                "type": "string",
                "title": label,
                "description": (
                    f"Required input for {op.display_name or op.operation_key}."
                ),
            }
    for name, prop in properties.items():
        if (
            name in required_names
            and name != "operation"
            and isinstance(prop, dict)
            and not prop.get("description")
        ):
            label = prop.get("title") or name.replace("_", " ").title()
            properties[name] = {
                **prop,
                "description": f"{label} is required for this operation.",
            }

    # Vendor REST/AWS/Google definitions currently expose only the generic
    # params/body envelopes. Keep the required identifiers in the main form,
    # but move the raw optional envelopes into Advanced so the primary form is
    # not just two empty JSON boxes. Native connectors that declare their own
    # fields (PostgreSQL bind params, for example) are untouched.
    generic_envelope_keys = {
        "params",
        "body",
        "operation",
        "timeout_seconds",
        "query",
        "resource",
        "mode",
        "max_results",
        "limit",
    }
    generic_contract = bool(definition.operations) and all(
        all(
            name in generic_envelope_keys
            or (
                isinstance(prop, dict)
                and bool(prop.get("x-mirror-into-params"))
            )
            for name, prop in (
                ((op.input_schema or {}).get("properties") or {}).items()
            )
        )
        for op in definition.operations.values()
    )
    if generic_contract:
        if "params" in properties:
            properties["params"] = {
                **properties["params"],
                "title": "Query parameters (optional)",
                "description": (
                    "Optional query or path values accepted by this operation. "
                    "Enter a JSON object of key/value pairs."
                ),
                "x-group": "advanced",
            }
        if "body" in properties:
            properties["body"] = {
                **properties["body"],
                "title": "Request body (optional)",
                "description": (
                    "Optional JSON body used by write operations. "
                    "Leave empty for read-only calls."
                ),
                "x-group": "advanced",
            }
    return {"type": "object", "properties": properties}


def _operations_meta_from_definitions(
    operations: dict[str, Any],
    selector_values: list[str] | None = None,
) -> dict[str, dict[str, Any]]:
    """Normalise declared operations into the shape the parameter builder wants.

    Shared by connector definitions and built-in nodes, which describe their
    operations in slightly different places but identical terms.

    ``selector_values`` is the full set of values the node's selector enum
    accepts. The panel builds its operation dropdown from the returned keys, so
    a declaration that omits one would make that value silently unselectable;
    any gap is filled with a minimal entry marked ``undeclared``.
    """
    meta: dict[str, dict[str, Any]] = {}

    def _record(op_key: str, fields: dict[str, Any]) -> None:
        # Connector definitions nest these under `input_schema`; built-in nodes
        # declare them at the top level. Read whichever is present rather than
        # requiring one spelling, or half the ecosystem silently loses fields.
        schema_block = fields.get("input_schema") or {}
        schema_properties = schema_block.get("properties") or {}
        nested_params = schema_properties.get("params")
        nested_properties = {}
        nested_required = []
        if isinstance(nested_params, dict):
            nested_properties = nested_params.get("properties") or {}
            nested_required = list(nested_params.get("required") or [])
        props = list(fields.get("properties") or schema_properties)
        required = list(fields.get("required") or schema_block.get("required") or [])
        if nested_required:
            props.extend(name for name in nested_properties if name not in props)
            required = [name for name in required if name != "params"]
            required.extend(name for name in nested_required if name not in required)
        # Required identifiers are sometimes declared without a matching
        # property entry. Treat them as operation inputs so the panel shows
        # them only for the operations that actually consume them.
        for name in required:
            if name not in props:
                props.append(name)
        meta[op_key] = {
            "idempotency": fields.get("idempotency", ""),
            "retryable": fields.get("retryable", False),
            "display_name": fields.get("display_name") or op_key.replace("_", " ").title(),
            "description": fields.get("description", ""),
            "properties": props,
            "required": required,
            "output_preview": fields.get("output_preview") or fields.get("output_schema") or None,
        }

    for op_key, op in operations.items():
        if isinstance(op, dict):
            _record(op_key, op)
            continue
        _record(op_key, {
            "idempotency": getattr(op, "idempotency", ""),
            "retryable": getattr(op, "retryable", False),
            "display_name": getattr(op, "display_name", ""),
            "description": getattr(op, "description", ""),
            "input_schema": getattr(op, "input_schema", None) or {},
            "output_preview": getattr(op, "output_schema", None),
        })

    if selector_values:
        declared = set(meta)
        for value in selector_values:
            if value not in declared:
                meta[value] = {
                    "idempotency": "",
                    "retryable": False,
                    "display_name": value.replace("_", " ").title(),
                    "description": "",
                    "properties": [],
                    "required": [],
                    "output_preview": None,
                    # Marks the entry as invented to keep the enum complete.
                    # Undeclared, so the panel never treats it as authoritative.
                    "undeclared": True,
                }
    return meta


def _selector_values(
    source: Any,
    param_schema: dict[str, Any],
    selector: str | None = None,
) -> list[str]:
    """Full set of values the node's selector enum accepts.

    ``param_schema`` is a JSON Schema, so a connector's enum is read straight
    from it. Built-in nodes pass the pydantic field annotation instead, where an
    enum arrives as a ``typing.Literal`` rather than a JSON-schema ``enum``.
    """
    selector = selector or "operation"
    prop = (param_schema or {}).get("properties", {}).get(selector) or {}
    values = prop.get("enum")
    if isinstance(values, list):
        return [str(v) for v in values]

    params_cls = getattr(source, "parameters_schema", None)
    field = getattr(params_cls, "model_fields", {}).get(selector) if params_cls else None
    annotation = getattr(field, "annotation", None) if field else None
    if annotation is None:
        return []
    if hasattr(annotation, "__args__"):
        return [str(a) for a in getattr(annotation, "__args__") if isinstance(a, str)]
    return []


import threading
import time

_CATALOG_LOCK = threading.Lock()
_CATALOG_CACHE_TIME: float = 0.0
_CATALOG_CACHE_TTL: float = 300.0  # 5 minutes
_CACHED_REGISTRY_LEN: int = -1
_CACHED_NODE_REGISTRY_LEN: int = -1
_CACHED_CONNECTOR_ENTRIES: list[dict] | None = None
_CACHED_ALL_NODES: list[dict] | None = None
_CACHED_COMPACT_NODES: list[dict] | None = None
_CACHED_NODE_PARAMS: dict[str, dict] = {}
_CACHED_NODE_SCHEMAS: dict[str, dict] = {}


def invalidate_catalog_cache() -> None:
    """Clear in-memory catalog caches when nodes or connectors are registered."""
    global _CATALOG_CACHE_TIME, _CACHED_REGISTRY_LEN, _CACHED_NODE_REGISTRY_LEN
    global _CACHED_CONNECTOR_ENTRIES, _CACHED_ALL_NODES, _CACHED_COMPACT_NODES
    with _CATALOG_LOCK:
        _CATALOG_CACHE_TIME = 0.0
        _CACHED_REGISTRY_LEN = -1
        _CACHED_NODE_REGISTRY_LEN = -1
        _CACHED_CONNECTOR_ENTRIES = None
        _CACHED_ALL_NODES = None
        _CACHED_COMPACT_NODES = None
        _CACHED_NODE_PARAMS.clear()
        _CACHED_NODE_SCHEMAS.clear()


def _is_cache_valid() -> bool:
    if _CACHED_ALL_NODES is None:
        return False
    if (time.time() - _CATALOG_CACHE_TIME) > _CATALOG_CACHE_TTL:
        return False
    registry = _get_connector_registry()
    if registry.is_initialized() and len(registry.list_all()) != _CACHED_REGISTRY_LEN:
        return False
    if len(NODE_REGISTRY) != _CACHED_NODE_REGISTRY_LEN:
        return False
    return True


def _is_compact_cache_valid() -> bool:
    if _CACHED_COMPACT_NODES is None:
        return False
    if (time.time() - _CATALOG_CACHE_TIME) > _CATALOG_CACHE_TTL:
        return False
    registry = _get_connector_registry()
    if registry.is_initialized() and len(registry.list_all()) != _CACHED_REGISTRY_LEN:
        return False
    if len(NODE_REGISTRY) != _CACHED_NODE_REGISTRY_LEN:
        return False
    return True


def _connector_catalog_entries(*, compact: bool = False) -> list[dict]:
    """Catalog entries for connector-only node types (Phase 23).

    Node classes always win at execution time; connectors only appear
    here for node types with no built-in class. ``compact=True`` skips the
    expensive per-operation field extraction that the compact editor
    catalog omits anyway.
    """
    global _CACHED_CONNECTOR_ENTRIES, _CACHED_REGISTRY_LEN
    registry = _get_connector_registry()
    if not registry.is_initialized():
        from app.connectors import register_builtin_connectors
        register_builtin_connectors()
        registry = _get_connector_registry()
    if not registry.is_initialized():
        return []

    curr_reg_len = len(registry.list_all())
    if (
        not compact
        and _CACHED_CONNECTOR_ENTRIES is not None
        and curr_reg_len == _CACHED_REGISTRY_LEN
        and (time.time() - _CATALOG_CACHE_TIME) <= _CATALOG_CACHE_TTL
    ):
        return _CACHED_CONNECTOR_ENTRIES

    entries: list[dict] = []
    for connector in registry.list_all():
        if is_hidden_in_catalog(connector.connector_id):
            continue
        definition = registry.get_definition(connector.connector_id)
        for node_type in connector.node_types:
            if node_type in NODE_REGISTRY or is_hidden_in_catalog(node_type):
                continue
            def_cat = (definition.category if definition and definition.category else "connectors").lower()
            if def_cat in ("marketing", "content", "seo"):
                category = "Marketing"
            elif def_cat in ("communication",):
                category = "Communication"
            elif def_cat in ("database", "storage"):
                category = "Database"
            elif def_cat in ("crm", "sales", "support", "customer_support"):
                category = "CRM"
            elif def_cat in ("finance", "accounting", "payments"):
                category = "Finance"
            elif def_cat in ("productivity",):
                category = "Productivity"
            elif def_cat in ("developer", "devops"):
                category = "Developer"
            elif def_cat in ("ai",):
                category = "AI"
            elif def_cat in ("transform",):
                category = "Transform"
            elif def_cat in ("logic", "flow"):
                category = "Logic"
            else:
                category = "Connectors"

            credential_types = []
            if definition is not None and definition.credential_types:
                for cred_key, cred_type in definition.credential_types.items():
                    cred_props = (cred_type.validation_schema or {}).get("properties") or {}
                    if cred_type.secret_fields or cred_props:
                        credential_types.append(cred_key)
            idempotency = "conditionally_idempotent"
            operations_meta: dict[str, dict] = {}
            if definition is not None and definition.operations:
                idems = {op.idempotency for op in definition.operations.values()}
                if len(idems) == 1:
                    idempotency = next(iter(idems))
                else:
                    idempotency = "conditionally_idempotent"
                if not compact:
                    operations_meta = _operations_meta_from_definitions(definition.operations)

            param_schema = _connector_parameters_schema(connector.connector_id)
            fields: list[dict] = []
            if not compact:
                fields = [
                    f.model_dump()
                    for f in ParameterSchemaBuilder.extract_from_json_schema(param_schema, operations_meta)
                ]
                from app.connectors.option_sources import source_for

                for field in fields:
                    source = source_for(connector.connector_id, field["name"])
                    if source:
                        field["options_source"] = source

            entry = {
                "type": node_type,
                "connector_key": connector.connector_id,
                "version": connector.version,
                "display_name": connector.name,
                "description": connector.description,
                "category": category,
                "connector_category": def_cat,
                "is_connector": True,
                "icon": "connector",
                "credential_types": credential_types,
                "input_handles": ["main"],
                "output_handles": ["main"],
                "idempotency": idempotency,
                "parameters_schema": param_schema,
            }
            if not compact:
                entry["operations"] = operations_meta
                entry["fields"] = fields
            entries.append(entry)

    if not compact:
        _CACHED_CONNECTOR_ENTRIES = entries
    _CACHED_REGISTRY_LEN = curr_reg_len
    return entries


def _build_and_cache_compact_catalog() -> list[dict]:
    """Build the editor's lightweight catalog without full field extraction.

    ``compact=true`` never includes ``fields``/``operations``; building and
    caching that shape directly avoids running ParameterSchemaBuilder across
    all ~490 node/connector types on first editor load. Per-node details are
    resolved lazily by ``/nodes/{type}/parameters``.
    """
    global _CACHED_COMPACT_NODES, _CATALOG_CACHE_TIME
    global _CACHED_NODE_REGISTRY_LEN, _CACHED_REGISTRY_LEN
    with _CATALOG_LOCK:
        if _is_compact_cache_valid() and _CACHED_COMPACT_NODES is not None:
            return _CACHED_COMPACT_NODES

        compact_nodes: list[dict] = []
        for node in list_nodes():
            node_copy = {
                key: value
                for key, value in node.items()
                if key not in ("fields", "operations")
            }
            node_copy["operation_selector"] = node.get("operation_selector") or "operation"
            compact_nodes.append(node_copy)
        compact_nodes.extend(_connector_catalog_entries(compact=True))

        _CACHED_COMPACT_NODES = compact_nodes
        _CACHED_NODE_REGISTRY_LEN = len(NODE_REGISTRY)
        registry = _get_connector_registry()
        _CACHED_REGISTRY_LEN = len(registry.list_all()) if registry.is_initialized() else 0
        _CATALOG_CACHE_TIME = time.time()
        return compact_nodes


def _build_and_cache_full_catalog() -> list[dict]:
    global _CACHED_ALL_NODES, _CATALOG_CACHE_TIME, _CACHED_NODE_REGISTRY_LEN, _CACHED_REGISTRY_LEN
    with _CATALOG_LOCK:
        if _is_cache_valid() and _CACHED_ALL_NODES is not None:
            return _CACHED_ALL_NODES

        builtin_nodes = list_nodes()
        enriched_nodes = []
        for node in builtin_nodes:
            node_copy = dict(node)
            schema = node.get("parameters_schema") or {}
            selector = node.get("operation_selector")
            operations_meta = _operations_meta_from_definitions(
                node.get("operations") or {},
                _selector_values(node, schema, selector),
            )
            node_copy["operation_selector"] = selector or "operation"
            node_copy["operations"] = operations_meta
            node_copy["fields"] = [
                f.model_dump()
                for f in ParameterSchemaBuilder.extract_from_json_schema(
                    schema, operations_meta, selector=node.get("operation_selector")
                )
            ]
            from app.connectors.option_sources import source_for

            trigger_sources = {
                "google_sheets_trigger": "google_sheets",
                "salesforce_poll_trigger": "salesforce",
                "hubspot_trigger": "hubspot",
            }
            source_key = trigger_sources.get(node.get("type") or "") or (node.get("type") or "")
            for field in node_copy["fields"]:
                source = source_for(source_key, field["name"])
                if source:
                    field["options_source"] = source
            enriched_nodes.append(node_copy)

            ntype = node.get("type")
            if ntype:
                node_cls = NODE_REGISTRY.get(ntype)
                _CACHED_NODE_SCHEMAS[ntype] = (
                    node_cls.parameters_schema.model_json_schema() if node_cls else schema
                )
                _CACHED_NODE_PARAMS[ntype] = {
                    "node_type": ntype,
                    "display_name": node.get("display_name", ntype),
                    "description": node.get("description", ""),
                    "category": node.get("category", "General"),
                    "credential_types": node.get("credential_types", []),
                    "idempotency": node.get("idempotency", "conditionally_idempotent"),
                    "parameters_schema": _CACHED_NODE_SCHEMAS[ntype],
                    "operation_selector": selector or "operation",
                    "operations": operations_meta,
                    "fields": node_copy["fields"],
                }

        conn_entries = _connector_catalog_entries()
        for entry in conn_entries:
            ntype = entry["type"]
            _CACHED_NODE_SCHEMAS[ntype] = entry["parameters_schema"]
            _CACHED_NODE_PARAMS[ntype] = {
                "node_type": ntype,
                "connector_key": entry.get("connector_key", ntype),
                "display_name": entry["display_name"],
                "description": entry["description"],
                "category": entry["category"],
                "credential_types": entry["credential_types"],
                "idempotency": entry["idempotency"],
                "parameters_schema": entry["parameters_schema"],
                "operations": entry.get("operations", {}),
                "fields": entry.get("fields", []),
            }

        all_nodes = enriched_nodes + conn_entries
        _CACHED_ALL_NODES = all_nodes
        _CACHED_NODE_REGISTRY_LEN = len(NODE_REGISTRY)
        registry = _get_connector_registry()
        _CACHED_REGISTRY_LEN = len(registry.list_all()) if registry.is_initialized() else 0
        _CATALOG_CACHE_TIME = time.time()
        return all_nodes


@router.get("")
def get_nodes(
    compact: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if compact:
        # `fields` and `operations` account for most of the catalog payload
        # and are only needed for the node being edited. The compact cache is
        # built without paying for that extraction across every node type.
        nodes = (
            _CACHED_COMPACT_NODES
            if _is_compact_cache_valid() and _CACHED_COMPACT_NODES is not None
            else _build_and_cache_compact_catalog()
        )
    else:
        nodes = (
            _CACHED_ALL_NODES
            if _is_cache_valid() and _CACHED_ALL_NODES is not None
            else _build_and_cache_full_catalog()
        )
    hidden = _hidden_node_types(db, user)
    if hidden:
        nodes = [n for n in nodes if n.get("type") not in hidden]
    return ok(nodes)


@router.get("/stats")
def get_node_stats(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Small counts payload for pages that only need the catalog size."""
    nodes = (
        _CACHED_COMPACT_NODES
        if _is_compact_cache_valid() and _CACHED_COMPACT_NODES is not None
        else _build_and_cache_compact_catalog()
    )
    hidden = _hidden_node_types(db, user)
    if hidden:
        nodes = [n for n in nodes if n.get("type") not in hidden]
    built_in = sum(1 for n in nodes if not n.get("is_connector"))
    return ok({
        "total": len(nodes),
        "built_in": built_in,
        "connectors": len(nodes) - built_in,
    })


@router.get("/{node_type}/schema")
def get_node_schema(
    node_type: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if node_type in _hidden_node_types(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node type '{node_type}'.")
    if _is_cache_valid() and node_type in _CACHED_NODE_SCHEMAS:
        return ok(_CACHED_NODE_SCHEMAS[node_type])

    # Direct resolution: avoid building the full catalog for a single node.
    node_cls = NODE_REGISTRY.get(node_type)
    if node_cls is not None:
        return ok(node_cls.parameters_schema.model_json_schema())
    for entry in _connector_catalog_entries():
        if entry["type"] == node_type:
            return ok(entry["parameters_schema"])
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node type '{node_type}'.")


@router.get("/{node_type}/parameters")
def get_node_parameters(
    node_type: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return enriched parameter fields, operation metadata, and credentials requirements."""
    if node_type in _hidden_node_types(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node type '{node_type}'.")
    if _is_cache_valid() and node_type in _CACHED_NODE_PARAMS:
        return ok(_CACHED_NODE_PARAMS[node_type])

    node_cls = NODE_REGISTRY.get(node_type)
    if node_cls is not None:
        schema = node_cls.parameters_schema.model_json_schema()
        selector = getattr(node_cls, "operation_selector", None)
        operations_meta = _operations_meta_from_definitions(
            getattr(node_cls, "operations", {}) or {},
            _selector_values(node_cls, schema, selector),
        )
        fields = [
            f.model_dump()
            for f in ParameterSchemaBuilder.extract_from_json_schema(
                schema, operations_meta, selector=selector
            )
        ]
        trigger_sources = {
            "google_sheets_trigger": "google_sheets",
            "salesforce_poll_trigger": "salesforce",
            "hubspot_trigger": "hubspot",
        }
        source_key = trigger_sources.get(node_type)
        if source_key:
            from app.connectors.option_sources import source_for

            for field in fields:
                source = source_for(source_key, field["name"])
                if source:
                    field["options_source"] = source
        return ok({
            "node_type": node_type,
            "display_name": node_cls.display_name,
            "description": node_cls.description,
            "category": node_cls.category,
            "credential_types": node_cls.credential_types,
            "idempotency": node_cls.idempotency,
            "parameters_schema": schema,
            "operation_selector": selector or "operation",
            "operations": operations_meta,
            "fields": fields,
        })
    for entry in _connector_catalog_entries():
        if entry["type"] == node_type:
            return ok({
                "node_type": node_type,
                "connector_key": entry.get("connector_key", node_type),
                "display_name": entry["display_name"],
                "description": entry["description"],
                "category": entry["category"],
                "credential_types": entry["credential_types"],
                "idempotency": entry["idempotency"],
                "parameters_schema": entry["parameters_schema"],
                "operations": entry.get("operations", {}),
                "fields": entry.get("fields", []),
            })
    raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown node type '{node_type}'.")
