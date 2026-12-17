"""Shared API helpers: response envelope (spec 9), pagination, workflow validation."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Query, status

from app.config import get_settings
from app.engine.errors import WorkflowValidationError
from app.engine.graph import build_graph, topological_sort, validate_graph
from app.schemas.workflow import Workflow

TERMINAL_STATUSES = frozenset({"success", "failed", "cancelled", "timeout"})


def ok(data: Any = None, meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Everything returns {"data": ..., "meta": ...} (spec 9)."""
    body: dict[str, Any] = {"data": data}
    if meta is not None:
        body["meta"] = meta
    return body


def page_params(
    page: int = Query(default=1, ge=1),
    pageSize: int = Query(default=50, ge=1),
) -> tuple[int, int]:
    """Validate pagination even for endpoints that declare plain int
    defaults (and therefore do not get FastAPI's Query constraints)."""
    try:
        page_num = int(page)
    except (TypeError, ValueError):
        page_num = 0
    if page_num < 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Query parameter 'page' must be greater than or equal to 1.",
        )
    try:
        requested_size = int(pageSize)
    except (TypeError, ValueError):
        requested_size = 0
    if requested_size < 1:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Query parameter 'pageSize' must be greater than or equal to 1.",
        )
    size = min(requested_size, get_settings().page_size_max)
    return page_num, size


def _pin_connector_definition_versions(payload: dict) -> None:
    """Pin each connector node to the active definition version.

    Existing pins are verified instead of silently upgraded. Execution still
    uses the active connector implementation, but the saved definition version
    makes upgrades visible and blocks an operation that the pinned version did
    not expose.
    """
    nodes = payload.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        return
    try:
        from app.connectors import ensure_builtin_connectors, get_registry

        ensure_builtin_connectors()
        registry = get_registry()
        by_node_type: dict[str, str] = {}
        for info in registry.list_all():
            for node_type in info.node_types:
                by_node_type[node_type] = info.connector_id
    except Exception:
        return
    for node in nodes:
        if not isinstance(node, dict):
            continue
        node_type = str(node.get("type") or "")
        connector_key = by_node_type.get(node_type, node_type)
        active = registry.get_definition(connector_key)
        if active is None:
            continue
        pinned = str(node.get("connector_version") or "").strip()
        if pinned:
            definition = registry.get_definition(connector_key, pinned)
            if definition is None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Node '{node_type}' is pinned to unavailable connector version {pinned}.",
                )
            operation = str((node.get("parameters") or {}).get("operation") or "").strip()
            canonical_operation = operation
            if operation and connector_key == "salesforce":
                from app.connectors.salesforce_definition import normalize_salesforce_operation

                canonical_operation = normalize_salesforce_operation(operation)
            if operation and canonical_operation not in definition.operations:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Node '{node_type}' operation '{operation}' does not exist in pinned version {pinned}.",
                )
        else:
            node["connector_version"] = active.connector_version


def validate_workflow_payload(payload: dict) -> Workflow:
    """Parse + graph-validate a workflow JSON body; 422 with a readable detail.

    Draft semantics (Phase 24): the API validates the graph structure
    (types, handles, connections, cycles, settings) but not each node's
    parameters, so an unconfigured node never blocks saving a workflow
    from the UI. Parameter correctness is enforced by the engine at run
    time, where it surfaces as a node error.
    """
    import logging
    _log = logging.getLogger("app.validate")
    try:
        # Trim workflow name before validation
        if "name" in payload and isinstance(payload["name"], str):
            payload = {**payload, "name": payload["name"].strip()}
        _pin_connector_definition_versions(payload)
        workflow = Workflow.model_validate(payload)
        validate_graph(workflow, validate_params=False)
        topological_sort(build_graph(workflow))
    except (ValueError, WorkflowValidationError) as exc:
        nodes_raw = payload.get("nodes")
        node_types = [n.get("type") for n in nodes_raw if isinstance(n, dict)] if isinstance(nodes_raw, list) else []
        _log.error("Validation failed: %s | payload keys=%s node_types=%s",
                   exc, list(payload.keys()), node_types)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    return workflow
