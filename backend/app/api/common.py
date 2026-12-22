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


def _pin_connector_definition_versions(
    payload: dict,
    db: Any = None,
    workspace: Any = None,
    user_id: int | None = None,
) -> None:
    """Pin each connector node to the workspace's installed release version.

    Existing pins are verified against the immutable release catalog (falling
    back to the registry snapshot for legacy tests) instead of silently
    upgraded. New connector nodes inherit the workspace installation's active
    version, or the latest published active release when none exists.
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
            by_node_type[info.connector_id] = info.connector_id
            for node_type in info.node_types:
                by_node_type[node_type] = info.connector_id
        for definition in registry.list_definitions():
            for op in definition.operations.values():
                for node_type in getattr(op, "node_types", []) or []:
                    by_node_type.setdefault(node_type, definition.connector_key)
            for trig in definition.triggers.values():
                for node_type in getattr(trig, "node_types", []) or []:
                    by_node_type.setdefault(node_type, definition.connector_key)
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
            definition = None
            if db is not None:
                try:
                    from app.connectors.versioning.diff import parse_definition
                    from app.services.connector_releases import (
                        ensure_release_for_definition,
                        get_release,
                        release_integrity_ok,
                    )

                    release = get_release(db, connector_key, pinned)
                    if release is None and registry.get_definition(connector_key, pinned) is not None:
                        release = ensure_release_for_definition(db, connector_key, pinned)
                    if release is not None:
                        if not release_integrity_ok(release):
                            raise HTTPException(
                                status.HTTP_422_UNPROCESSABLE_CONTENT,
                                f"Pinned connector version {pinned} failed integrity verification.",
                            )
                        definition = parse_definition(release.definition_json)
                except HTTPException:
                    raise
                except Exception:
                    definition = None
            if definition is None:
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
            target_version = None
            if db is not None:
                try:
                    from app.services.connector_installations import resolve_default_version

                    target_version = resolve_default_version(
                        db,
                        connector_key,
                        workspace,
                        user_id=user_id,
                        ensure_release=True,
                    )
                except Exception:
                    target_version = None
            node["connector_version"] = target_version or active.connector_version


def validate_workflow_payload(
    payload: dict,
    *,
    db: Any = None,
    workspace_id: str | None = None,
    user_id: int | None = None,
    workspace: Any = None,
) -> Workflow:
    """Parse + graph-validate a workflow JSON body; 422 with a readable detail.

    Draft semantics (Phase 24): the API validates the graph structure
    (types, handles, connections, cycles, settings) but not each node's
    parameters, so an unconfigured node never blocks saving a workflow
    from the UI. Parameter correctness is enforced by the engine at run
    time, where it surfaces as a node error.
    """
    import logging
    _log = logging.getLogger("app.validate")
    if workspace is None and db is not None:
        try:
            if workspace_id:
                from app.models import Workspace

                workspace = db.get(Workspace, workspace_id)
            elif user_id is not None:
                from app.models import User
                from app.services.connector_installations import resolve_workspace

                actor = db.get(User, user_id)
                if actor is not None:
                    workspace = resolve_workspace(db, actor, None)
        except Exception:
            workspace = None
    try:
        # Trim workflow name before validation
        if "name" in payload and isinstance(payload["name"], str):
            payload = {**payload, "name": payload["name"].strip()}
        _pin_connector_definition_versions(
            payload, db=db, workspace=workspace, user_id=user_id
        )
        workflow = Workflow.model_validate(payload)
        validate_graph(workflow, validate_params=False)
        topological_sort(build_graph(workflow))
    except HTTPException:
        raise
    except (ValueError, WorkflowValidationError) as exc:
        nodes_raw = payload.get("nodes")
        node_types = [n.get("type") for n in nodes_raw if isinstance(n, dict)] if isinstance(nodes_raw, list) else []
        _log.error("Validation failed: %s | payload keys=%s node_types=%s",
                   exc, list(payload.keys()), node_types)
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc))
    return workflow
