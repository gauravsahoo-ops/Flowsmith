"""Workflow CRUD endpoints (spec 9).

The canvas will PUT the full workflow JSON on every debounced save;
validation reuses the engine's graph checks so a broken graph is
rejected before it is stored. `version` bumps on each save so
executions can run the exact saved version (spec 24.2/24.3).

Access control (security phase): owners have full control, shared
users have view or edit, everything else is a 404.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

logger = logging.getLogger("workflows")

from app.audit import (
    WORKFLOW_ACTIVATE,
    WORKFLOW_CREATE,
    WORKFLOW_DEACTIVATE,
    WORKFLOW_DELETE,
    WORKFLOW_DUPLICATE,
    WORKFLOW_IMPORT,
    WORKFLOW_SHARE,
    WORKFLOW_UPDATE,
    log_event,
)
from app.api.access import (
    PERMISSION_VIEW,
    accessible_ids_select,
    batch_permissions,
    get_permission,
    get_workflow,
    is_owner,
    validate_connector_ownership,
    workspace_can_edit,
)
from app.api.auth import get_current_user
from app.api.common import ok, page_params, validate_workflow_payload
from app.db import get_db
from app.importexport import WorkflowImportError, build_export, parse_import, sanitize_workflow_data
from app.models import (
    Credential,
    Execution,
    ExecutionStep,
    PollingTrigger,
    ScheduleTrigger,
    User,
    WebhookTrigger,
    WorkflowRecord,
    WorkflowShare,
    WorkflowVersionRecord,
    Workspace,
)
from app.services.tenants import ensure_tenant_workspace, tenant_for_user
from app.nodes.registry import NODE_REGISTRY
from app.repositories.workflows import WorkflowRepository
from app.schemas.workflow import Workflow
from app.engine.expressions import resolve as resolve_expression, build_node_name_map
from app.engine.redact import redact_sensitive
from app.triggers.activation import (
    add_activation_trigger,
    build_activation_readiness,
    has_activation_trigger,
)
from app.triggers.paths import (
    PATH_TRIGGER_TYPES,
    PROVIDER_TRIGGER_TYPES,
    regenerate_trigger_path,
    validate_trigger_path,
)
from app.triggers.registry import sync_webhooks

router = APIRouter(prefix="/api/workflows", tags=["workflows"])

# First-item outputs for upstream-field discovery, keyed by workflow id and
# upstream node ids. The raw results payload can be tens of MB; recomputing
# it for every expression field on a page is unnecessary. Entries are
# invalidated when the workflow's newest execution id changes.
_UF_OUTPUTS_CACHE: dict[
    tuple[str, tuple[str, ...]], tuple[str | None, dict[str, dict[str, list[Any]]]]
] = {}
_UF_OUTPUTS_CACHE_MAX = 128

SHARE_TARGET = "workflow"


def _sync_triggers(db: Session) -> None:
    """Reconcile webhook/schedule registrations with active workflows."""
    sync_webhooks(db)


def _validate_webhook_paths(workflow: Workflow, db: Session, exclude_id: str | None = None) -> None:
    """Reject weak or duplicate paths for every public trigger type."""
    seen_paths: set[str] = set()
    for node in workflow.nodes:
        if node.type not in PATH_TRIGGER_TYPES:
            continue
        try:
            path = validate_trigger_path(node.type, node.parameters.get("path"))
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
        if not path:
            continue
        if path in seen_paths:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"Webhook path '{path}' is already used by another trigger in this workflow.",
            )
        seen_paths.add(path)
        conditions = [WebhookTrigger.path == path]
        if exclude_id:
            conditions.append(WebhookTrigger.workflow_id != exclude_id)
        other = db.scalar(select(WebhookTrigger).where(*conditions))
        if other is not None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"Webhook path '{path}' is already used by another active workflow.",
            )


def _regenerate_trigger_paths(
    workflow: Workflow,
    db: Session,
    *,
    only_when_needed: bool,
) -> None:
    """Give copied/imported workflows fresh callback paths.

    Provider registrations are intentionally never copied, so provider paths
    must always be regenerated.  Generic paths are preserved when they are
    already strong and unused; duplicate always regenerates every path.
    """
    for node in workflow.nodes:
        if node.type not in PATH_TRIGGER_TYPES:
            continue
        raw_path = node.parameters.get("path")
        try:
            current = validate_trigger_path(node.type, raw_path)
        except ValueError:
            current = ""
        needs_new = not current or not only_when_needed
        if not needs_new and node.type in PROVIDER_TRIGGER_TYPES:
            needs_new = True
        if not needs_new and current:
            other = db.scalar(
                select(WebhookTrigger).where(
                    WebhookTrigger.path == current,
                    WebhookTrigger.workflow_id != workflow.id,
                )
            )
            needs_new = other is not None
        if needs_new:
            node.parameters["path"] = regenerate_trigger_path(node.type, raw_path)


DATA_LOAD_NODE_TYPES = frozenset({
    "flowsmith.data_load",
    "csv_parser",
    "data_load",
    "csv",
})


def _validate_credential_refs(
    workflow: Workflow, user: User, db: Session, allow_unbound: bool = False
) -> None:
    """Validate credentials referenced by nodes.

    If allow_unbound is True (e.g. on import, templates, or AI workflow drafts),
    placeholder credentials are removed from node.credentials so the workflow can
    be loaded into the canvas for configuration without raising 422. Concrete
    but unresolvable references are kept: run-time validation then rejects them
    with a typed CREDENTIAL_NOT_FOUND issue instead of silently dropping the
    binding the user asked for. If the user has a valid credential of the
    matching type, it is automatically bound.
    """
    for node in workflow.nodes:
        if node.type in DATA_LOAD_NODE_TYPES:
            # CSV Parser/DataLoad auth lives in parameters. Drop stale
            # node-level credential IDs from imported workflows.
            if node.credentials:
                node.credentials = {}
            continue
        if not node.credentials:
            continue
        node_cls = NODE_REGISTRY.get(node.type)
        supported_cred_types: set[str] = set()
        if node_cls is not None:
            supported_cred_types = set(node_cls.credential_types or [])
        else:
            # Check registered connectors
            from app.connectors import ensure_builtin_connectors, get_registry as get_connector_registry

            ensure_builtin_connectors()
            c_reg = get_connector_registry()
            p_conn = c_reg.primary_for_node_type(node.type)
            if p_conn is not None:
                c_id = getattr(p_conn, "connector_id", None) or node.type
                supported_cred_types.add(c_id)
                try:
                    c_def = c_reg.get_definition(c_id)
                    if c_def and getattr(c_def, "operations", None):
                        for op in c_def.operations.values():
                            cred_require = getattr(op, "credential_require", None)
                            if cred_require:
                                supported_cred_types.add(cred_require)
                except Exception:
                    pass

        for cred_type, cred_id in list(node.credentials.items()):
            is_placeholder = (
                not cred_id
                or cred_id.startswith("$")
                or cred_id.lower() in ("placeholder", "none", "null", "undefined")
            )

            # If node class explicitly specifies credentials and cred_type is not supported
            if supported_cred_types and cred_type not in supported_cred_types:
                if allow_unbound or is_placeholder:
                    node.credentials.pop(cred_type, None)
                    continue
                else:
                    raise HTTPException(
                        status.HTTP_422_UNPROCESSABLE_CONTENT,
                        f"Node '{node.id}' ({node.type}) does not support '{cred_type}' credentials.",
                    )

            rec = None if is_placeholder else db.get(Credential, cred_id)
            if rec is not None:
                from app.credentials import access

                if access.can_use(db, user.id, rec):
                    # Valid existing credential accessible to this user
                    continue

            # Auto-heal: if user has an accessible credential of this type, link it
            from app.credentials import access

            candidates = [
                c for c in access.list_accessible(db, user.id) if c.type == cred_type
            ]
            user_cred = candidates[0] if candidates else None
            if user_cred is not None:
                node.credentials[cred_type] = user_cred.id
            elif is_placeholder:
                # Placeholder only: drop it so the node is ready for config
                # in the canvas.
                node.credentials.pop(cred_type, None)
            elif not allow_unbound:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Node '{node.id}' references an unknown credential.",
                )


def _to_dict(rec: WorkflowRecord, permission: str) -> dict[str, Any]:
    """The stored JSON plus record-level metadata.

    Owners and editors get real parameter values so the canvas can edit and
    persist them. View-only collaborators get sensitive-keyed values masked;
    they must never receive node-level credentials merely because they can
    open the workflow.
    """
    data = dict(rec.data)
    if permission not in ("owner", "edit"):
        data = redact_sensitive(data)
    pinned = bool(data.get("settings", {}).get("pinned", False))
    nodes = data.get("nodes")
    return {
        **data,
        "id": rec.id,
        "name": data.get("name", rec.name),
        "version": rec.version,
        "active": rec.active,
        "pinned": pinned,
        "permission": permission,
        "workspace_id": rec.workspace_id,
        "node_count": len(nodes) if isinstance(nodes, list) else 0,
        "created_at": rec.created_at,
        "updated_at": rec.updated_at,
    }


def _to_summary(row: Any, permission: str) -> dict[str, Any]:
    """List-row projection: metadata only, without the workflow graph.

    Returning every workflow's full nodes/edges for each row made the list
    endpoint scale with total graph size. The editor still fetches the full
    document from ``GET /api/workflows/{id}``.
    """
    data = getattr(row, "data", None)
    if isinstance(data, dict):
        pinned = bool((data.get("settings") or {}).get("pinned", False))
        nodes = data.get("nodes")
        node_count = len(nodes) if isinstance(nodes, list) else 0
        name = data.get("name", row.name)
    else:
        pinned = bool(getattr(row, "pinned", False))
        node_count = int(getattr(row, "node_count", 0) or 0)
        name = row.name
    return {
        "id": row.id,
        "name": name,
        "version": row.version,
        "active": row.active,
        "pinned": pinned,
        "permission": permission,
        "workspace_id": row.workspace_id,
        "node_count": node_count,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


@router.get("")
def list_workflows(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
    page: int = 1,
    pageSize: int = 50,
    summary: bool = False,
) -> dict:
    page, size = page_params(page=page, pageSize=pageSize)
    source = accessible_ids_select(db, user)
    repo = WorkflowRepository(db)
    if summary:
        rows, total = repo.list_summary_page(source, page=page, page_size=size)
        perms = batch_permissions(db, {r.id for r in rows}, user)
        return ok(
            [_to_summary(r, perms.get(r.id, "view")) for r in rows],
            {"page": page, "pageSize": size, "total": total},
        )
    recs, total = repo.list_page(source, page=page, page_size=size)
    perms = batch_permissions(db, {r.id for r in recs}, user)
    return ok(
        [_to_dict(r, perms.get(r.id, "view")) for r in recs],
        {"page": page, "pageSize": size, "total": total},
    )


@router.get("/stats")
def workflow_stats(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Accurate totals without loading the workflow list page."""
    source = accessible_ids_select(db, user)
    total = db.scalar(
        select(func.count())
        .select_from(WorkflowRecord)
        .where(WorkflowRecord.id.in_(source))
    ) or 0
    active = db.scalar(
        select(func.count())
        .select_from(WorkflowRecord)
        .where(WorkflowRecord.id.in_(source), WorkflowRecord.active.is_(True))
    ) or 0
    return ok({"total": int(total), "active": int(active)})


@router.get("/{workflow_id}/export")
def export_workflow(
    workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Export a workflow as a portable JSON document (native format)."""
    rec = get_workflow(db, workflow_id, user)
    return ok(build_export(rec.data))


@router.post("/import", status_code=status.HTTP_201_CREATED)
def import_workflow(
    body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Import a workflow from the export envelope, a native document, or
    a standard workflow JSON export (best-effort conversion of supported node types).

    A fresh workflow id is generated when the source id is missing or
    already taken, so re-importing never clobbers an existing workflow.
    Always creates the workflow in Draft / Inactive status without active triggers.
    """
    target_workspace_id = _resolve_workspace_id(
        db, user, body.get("workspace_id") if isinstance(body, dict) else None
    )
    if target_workspace_id is not None:
        from app.api.workspaces import _require_ws_member

        _require_ws_member(db, target_workspace_id, user)
        if not workspace_can_edit(db, target_workspace_id, user.id):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Workspace edit access is required to import into it.",
            )

    try:
        native = parse_import(body)
    except WorkflowImportError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    source_id = native.get("id")
    if not source_id or db.get(WorkflowRecord, source_id) is not None:
        native["id"] = f"wf_import_{uuid.uuid4().hex[:12]}"

    native["status"] = "draft"
    native["active"] = False

    workflow = validate_workflow_payload(
        native, db=db, workspace_id=target_workspace_id, user_id=user.id
    )
    validate_connector_ownership(db, user.id, workflow.nodes)
    _validate_credential_refs(workflow, user, db, allow_unbound=True)

    # Ensure imported trigger paths meet entropy/uniqueness requirements.
    # Provider paths are always fresh because provider registrations are not
    # copied and the source workflow may still be active.
    _regenerate_trigger_paths(workflow, db, only_when_needed=True)

    _validate_webhook_paths(workflow, db, exclude_id=workflow.id)

    if db.get(WorkflowRecord, workflow.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Workflow '{workflow.id}' already exists.")

    dumped_data = workflow.model_dump(mode="json")
    dumped_data["status"] = "draft"
    dumped_data["active"] = False

    rec = WorkflowRecord(
        id=workflow.id,
        user_id=user.id,
        workspace_id=target_workspace_id,
        name=workflow.name,
        description=workflow.settings.get("description", ""),
        version=workflow.version,
        active=False,
        data=dumped_data,
    )
    db.add(rec)
    db.flush()
    from app.services.connector_installations import sync_workflow_dependencies

    sync_workflow_dependencies(db, rec.id, dumped_data, target_workspace_id)
    ver = WorkflowVersionRecord(
        id=f"ver_{uuid.uuid4().hex[:12]}",
        workflow_id=workflow.id,
        version=workflow.version,
        data=dumped_data,
        user_id=user.id,
        is_active=True,
    )
    db.add(ver)
    db.commit()
    db.refresh(rec)
    log_event(db, WORKFLOW_IMPORT, target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id)
    return ok(_to_dict(rec, "owner"), meta={"imported": True, "source_id": source_id})


@router.post("/{workflow_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_workflow(
    workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Safely duplicate a workflow.

    Copies the complete workflow design:
    - Nodes, edges, layout, positions, viewport
    - Node configurations, mappings, expressions, error handling, settings
    - Generates a fresh unique workflow ID
    - Names the duplicate '{original_name} (Copy)'
    - Strictly excludes credentials, secrets, tokens, passwords, and auth headers
    - Strictly excludes active execution IDs, runtime states, pending jobs, and history
    - Regenerates webhook and trigger paths to guarantee uniqueness and entropy
    - Enforces Draft / Inactive lifecycle state (active = False, status = 'draft')
    - Never triggers or registers active schedules or executions
    """
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    raw_data = dict(rec.data or {})

    # Deep copy and sanitize data (strip credentials, secrets, runtime states)
    data = sanitize_workflow_data(raw_data, strip_credentials=True, strip_secrets=True)

    # Generate fresh unique workflow ID
    new_id = f"wf_{uuid.uuid4().hex[:12]}"
    while db.get(WorkflowRecord, new_id) is not None:
        new_id = f"wf_{uuid.uuid4().hex[:12]}"

    # Form duplicate name
    base_name = rec.name or data.get("name") or "Workflow"
    copy_suffix = "(Copy)"
    if not base_name.endswith(copy_suffix):
        new_name = f"{base_name} {copy_suffix}"
    else:
        new_name = f"{base_name} 2"

    data["id"] = new_id
    data["name"] = new_name
    data["version"] = 1
    data["status"] = "draft"
    data["active"] = False

    # Never carry a workspace the duplicating user cannot edit: doing so
    # would let a view/edit sharee clone a workflow into their account while
    # retaining the original workspace's environment variables and secrets.
    target_workspace_id = (
        rec.workspace_id
        if rec.workspace_id and workspace_can_edit(db, rec.workspace_id, user.id)
        else _tenant_default_workspace_id(db, user)
    )
    workflow = validate_workflow_payload(
        data, db=db, workspace_id=target_workspace_id, user_id=user.id
    )
    validate_connector_ownership(db, user.id, workflow.nodes)

    # Regenerate every public trigger path, including provider callbacks.
    _regenerate_trigger_paths(workflow, db, only_when_needed=False)

    _validate_webhook_paths(workflow, db, exclude_id=new_id)

    new_data = workflow.model_dump(mode="json")
    new_data["status"] = "draft"
    new_data["active"] = False

    new_rec = WorkflowRecord(
        id=new_id,
        user_id=user.id,
        workspace_id=target_workspace_id,
        name=new_name,
        description=rec.description or "",
        version=1,
        active=False,
        data=new_data,
    )
    db.add(new_rec)
    db.flush()
    from app.services.connector_installations import sync_workflow_dependencies

    sync_workflow_dependencies(db, new_id, new_data, target_workspace_id)

    ver = WorkflowVersionRecord(
        id=f"ver_{uuid.uuid4().hex[:12]}",
        workflow_id=new_id,
        version=1,
        data=new_data,
        user_id=user.id,
        is_active=True,
    )
    db.add(ver)
    db.commit()
    db.refresh(new_rec)

    log_event(db, WORKFLOW_DUPLICATE, target_type=SHARE_TARGET, target_id=new_rec.id, user_id=user.id)
    return ok(_to_dict(new_rec, "owner"), meta={"duplicated_from": workflow_id})


@router.get("/{workflow_id}")
def get_workflow_endpoint(
    workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    permission = get_permission(db, workflow_id, user)
    if permission is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    rec = WorkflowRepository(db).get(workflow_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    return ok(_to_dict(rec, permission))


def _tenant_default_workspace_id(db: Session, user: User) -> str | None:
    tenant = tenant_for_user(db, user)
    if tenant is None:
        return None
    workspace = ensure_tenant_workspace(db, tenant, tenant.founder_id)
    return workspace.id


def _resolve_workspace_id(db: Session, user: User, raw_workspace_id: Any) -> str | None:
    """Validate/assign the workflow's workspace inside the caller's tenant."""
    tenant = tenant_for_user(db, user)
    if raw_workspace_id in (None, ""):
        return _tenant_default_workspace_id(db, user)
    workspace_id = str(raw_workspace_id)
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found.")
    if tenant is not None and workspace.organization_id != tenant.id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found.")
    return workspace_id


@router.post("", status_code=status.HTTP_201_CREATED)
def create_workflow(body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    # Optional workspace assignment (Phase 31): env vars are scoped per
    # workspace, so a workflow must belong to one to use {{ $env.* }}.
    # Tenant users default to their tenant's General workspace. Resolve this
    # before pinning connector versions so new nodes inherit the workspace's
    # installed connector versions.
    workspace_id = _resolve_workspace_id(db, user, body.get("workspace_id"))
    if workspace_id is not None:
        from app.api.workspaces import _require_ws_member

        _require_ws_member(db, workspace_id, user)
        # Creating a workflow in a workspace is a write: a view-only member
        # must not be able to attach a workflow and read its environment.
        if not workspace_can_edit(db, workspace_id, user.id):
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Workspace edit access is required to create workflows in it.",
            )
    workflow = validate_workflow_payload(
        body, db=db, workspace_id=workspace_id, user_id=user.id
    )
    validate_connector_ownership(db, user.id, workflow.nodes)
    _validate_credential_refs(workflow, user, db, allow_unbound=True)
    # Phase 23/38: trigger-path entropy + uniqueness on CREATE too (it
    # previously ran only on update, so weak/duplicate paths slipped in).
    _validate_webhook_paths(workflow, db)
    # Check if a workflow with this id already exists (by record id)
    if db.get(WorkflowRecord, workflow.id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Workflow '{workflow.id}' already exists.")
    # Create the workflow record (version starts at 1)
    workflow_data = workflow.model_dump(mode="json")
    rec = WorkflowRecord(
        id=workflow.id,
        user_id=user.id,
        name=workflow.name,
        description=workflow.settings.get("description", ""),
        version=workflow.version,
        data=workflow_data,
        workspace_id=str(workspace_id) if workspace_id else None,
    )
    db.add(rec)
    db.flush()
    from app.services.connector_installations import sync_workflow_dependencies

    sync_workflow_dependencies(db, workflow.id, workflow_data, rec.workspace_id)
    # Create immutable version snapshot
    ver = WorkflowVersionRecord(
        id=f"ver_{uuid.uuid4().hex[:12]}",
        workflow_id=workflow.id,
        version=workflow.version,
        data=workflow_data,
        user_id=user.id,
        is_active=(workflow.version == 1),  # First version is active by default
    )
    db.add(ver)
    db.commit()
    db.refresh(rec)
    db.refresh(ver)
    log_event(db, WORKFLOW_CREATE, target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id)
    return ok(_to_dict(rec, "owner"), meta={"version_id": ver.id, "version": ver.version})


@router.put("/{workflow_id}")
def update_workflow(
    workflow_id: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    rec = get_workflow(db, workflow_id, user, require_edit=True, for_update=True)

    # Optional optimistic concurrency guard. The editor sends the version
    # it loaded; a stale tab must not silently overwrite a newer save.
    # Older API clients omit the field and keep the historical behavior.
    raw_expected = body.get("version") if isinstance(body, dict) else None
    if raw_expected is not None:
        try:
            expected_version = int(raw_expected)
        except (TypeError, ValueError):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Workflow version must be an integer.",
            ) from None
        if expected_version != rec.version:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                f"Workflow version conflict: expected {expected_version}, "
                f"current version is {rec.version}. Reload and retry.",
            )

    workflow = validate_workflow_payload(
        body, db=db, workspace_id=rec.workspace_id, user_id=user.id
    )
    validate_connector_ownership(db, user.id, workflow.nodes)
    _validate_credential_refs(workflow, user, db)
    _validate_webhook_paths(workflow, db, exclude_id=workflow_id)
    if workflow.id != workflow_id:
        raise HTTPException(status.HTTP_409_CONFLICT, "Workflow id in body does not match the URL.")
    new_version = rec.version + 1
    # Keep the stored document version in lockstep with the record and the
    # immutable snapshot; clients send the version they loaded.
    workflow.version = new_version
    # Immutable snapshot of the new version (workflow_versions row)
    ver_id = f"ver_{uuid.uuid4().hex[:12]}"
    ver = WorkflowVersionRecord(
        id=ver_id,
        workflow_id=workflow_id,
        version=new_version,
        data=workflow.model_dump(mode="json"),
        user_id=user.id,
        is_active=True,
    )
    db.add(ver)
    # Deactivate all older snapshots
    db.query(WorkflowVersionRecord).filter(
        WorkflowVersionRecord.workflow_id == workflow_id,
        WorkflowVersionRecord.version != new_version,
    ).update({"is_active": False})
    # Update the mutable latest record in place (workflows.id is the PK)
    rec.name = workflow.name
    rec.description = workflow.settings.get("description", "")
    rec.version = new_version
    latest_data = workflow.model_dump(mode="json")
    # Runtime static data belongs to the workflow record, not the editor
    # document. A normal save replaces the document; preserve the node-owned
    # static store so execution_data survives editor saves.
    existing_static = (rec.data or {}).get("static_data")
    if isinstance(existing_static, dict) and existing_static:
        latest_data["static_data"] = existing_static
    # Invariant: an active workflow must keep at least one event trigger.
    # Removing the last trigger from a live workflow therefore disarms it
    # instead of leaving an "active" graph that can only be run manually.
    deactivated_for_missing_trigger = rec.active and not has_activation_trigger(workflow)
    if deactivated_for_missing_trigger:
        rec.active = False
    rec.data = latest_data
    from app.services.connector_installations import sync_workflow_dependencies

    sync_workflow_dependencies(db, rec.id, latest_data, rec.workspace_id)
    db.commit()
    db.refresh(rec)
    log_event(db, WORKFLOW_UPDATE, target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id)
    if deactivated_for_missing_trigger:
        log_event(
            db, WORKFLOW_DEACTIVATE,
            target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id,
        )
    _sync_triggers(db)
    return ok(
        _to_dict(rec, get_permission(db, workflow_id, user) or "edit"),
        meta={
            "version_id": ver_id,
            "version": new_version,
            "deactivated_for_missing_trigger": deactivated_for_missing_trigger,
        },
    )


@router.patch("/{workflow_id}/active")
def set_active(
    workflow_id: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    active = body.get("active")
    if not isinstance(active, bool):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Field 'active' must be a boolean.")
    return ok(_set_active_impl(db, rec, user, active))


@router.patch("/{workflow_id}/pinned")
def set_pinned(
    workflow_id: str, body: dict, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    pinned = body.get("pinned")
    if not isinstance(pinned, bool):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Field 'pinned' must be a boolean.")
    data = dict(rec.data or {})
    settings = dict(data.get("settings") or {})
    settings["pinned"] = pinned
    data["settings"] = settings
    rec.data = data
    db.commit()
    db.refresh(rec)
    return ok({"id": rec.id, "pinned": pinned})


def _validate_activation_triggers(workflow: Workflow) -> None:
    """Require an activation trigger and validate trigger parameters."""
    from pydantic import ValidationError
    from app.nodes.schedule import ScheduleTriggerParams

    readiness = build_activation_readiness(workflow)
    if not readiness["can_activate"]:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            {
                "error": "trigger_required",
                "code": "TRIGGER_REQUIRED",
                "message": (
                    "Add a trigger before activating this workflow. Until then it "
                    "can only be run manually."
                ),
                "manual_run_available": True,
                "recommended_triggers": readiness["recommended_triggers"],
            },
        )

    for node in workflow.nodes:
        if node.type == "schedule":
            try:
                ScheduleTriggerParams.model_validate(node.parameters or {})
            except (ValidationError, ValueError) as exc:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_CONTENT,
                    f"Invalid schedule trigger configuration on node '{node.id}': {exc}",
                ) from exc


def _start_activation_run(
    db: Session, rec: WorkflowRecord, user: User
) -> str | None:
    """Queue one immediate execution when a workflow is activated.

    The regular schedule is still registered by ``_sync_triggers``; this run
    is a one-off start so activation has an immediate effect. Skip when the
    workflow is already running (spec 8.4) or when the feature is disabled.
    """
    from zoneinfo import ZoneInfo

    from app.api.executions import (
        has_running_execution,
        start_execution,
        workflow_workspace,
    )
    from app.config import get_settings
    from app.nodes.schedule import ScheduleTriggerParams

    if not get_settings().run_on_activation:
        return None
    if has_running_execution(db, rec.id):
        logger.info("activation run skipped workflow=%s: already running", rec.id)
        return None

    cron = ""
    tz_name = "UTC"
    schedule_rule = None
    for node in (rec.data or {}).get("nodes", []):
        if node.get("type") != "schedule":
            continue
        try:
            params = ScheduleTriggerParams.model_validate(node.get("parameters") or {})
        except Exception:
            continue
        if params.rules:
            schedule_rule = params.rules[0]
            cron = schedule_rule.to_cron()
            tz_name = schedule_rule.timezone
            break

    now = datetime.now(UTC)
    try:
        rule_tz = ZoneInfo(tz_name)
    except Exception:
        tz_name = "UTC"
        rule_tz = ZoneInfo(tz_name)
    start_at = schedule_rule.start_at_utc() if schedule_rule and schedule_rule.start_at else None
    if start_at is not None and start_at > now:
        # The schedule has not started yet; the regular scheduler will fire at start_at.
        return None
    local_now = now.astimezone(rule_tz)
    if start_at is not None:
        start_local = start_at.astimezone(rule_tz)
        trigger_item = {
            "timestamp": start_local.isoformat(),
            "window_start": start_local.isoformat(),
            "window_end": local_now.isoformat(),
            "cron": cron,
            "timezone": tz_name,
            "workflow_id": rec.id,
            "reason": "activation",
        }
    else:
        trigger_item = {
            "timestamp": local_now.isoformat(),
            "window_start": local_now.isoformat(),
            "window_end": local_now.isoformat(),
            "cron": cron,
            "timezone": tz_name,
            "workflow_id": rec.id,
            "reason": "activation",
        }
    try:
        execution_id = start_execution(
            db,
            workflow_id=rec.id,
            user_id=user.id,
            version=rec.version,
            workflow_data=rec.data,
            trigger="schedule",
            trigger_items=[trigger_item],
            workspace_id=workflow_workspace(db, rec.id),
        )
    except Exception:
        logger.exception("activation run failed workflow=%s", rec.id)
        return None
    logger.info("activation run queued workflow=%s execution=%s", rec.id, execution_id)
    return execution_id


def _set_active_impl(db: Session, rec: WorkflowRecord, user: User, active: bool) -> dict:
    """Shared activation logic (route + MCP tool)."""
    was_active = rec.active
    if active:
        wf = Workflow.model_validate(rec.data)
        _validate_webhook_paths(wf, db, exclude_id=rec.id)
        _validate_activation_triggers(wf)
    rec.active = active
    db.commit()
    db.refresh(rec)
    log_event(
        db,
        WORKFLOW_ACTIVATE if active else WORKFLOW_DEACTIVATE,
        target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id,
    )
    # Every activation/deactivation starts a fresh schedule cadence: drop the
    # previously registered schedule instances so the scheduler cannot reuse
    # a cached next-fire time from an earlier activation or schedule change.
    db.execute(delete(ScheduleTrigger).where(ScheduleTrigger.workflow_id == rec.id))
    db.commit()
    _sync_triggers(db)

    execution_id = None
    if active and not was_active:
        execution_id = _start_activation_run(db, rec, user)

    result = {"id": rec.id, "active": rec.active}
    if execution_id:
        result["execution_id"] = execution_id
    return result


@router.get("/{workflow_id}/activation-readiness")
def get_activation_readiness(
    workflow_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Whether this workflow can be armed, plus ranked trigger suggestions."""
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    try:
        workflow = Workflow.model_validate(rec.data)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Workflow data is invalid: {exc}",
        ) from exc
    readiness = build_activation_readiness(workflow)
    readiness.update({
        "workflow_id": rec.id,
        "workflow_name": workflow.name,
        "active": rec.active,
    })
    return ok(readiness)


@router.post("/{workflow_id}/activation-trigger")
def create_activation_trigger(
    workflow_id: str,
    body: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Add the chosen event trigger to the graph, save a version, and activate."""
    rec = get_workflow(db, workflow_id, user, require_edit=True, for_update=True)
    raw_type = (body or {}).get("trigger_type")
    trigger_type = str(raw_type or "").strip().lower()
    if not trigger_type:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Field 'trigger_type' is required.",
        )
    if trigger_type not in {"schedule", "webhook", "form_trigger", "chat_trigger", "error_trigger"}:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Unsupported activation trigger '{trigger_type}'.",
        )
    raw_parameters = (body or {}).get("parameters")
    if raw_parameters is not None and not isinstance(raw_parameters, dict):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Field 'parameters' must be an object.",
        )
    if raw_parameters is not None and trigger_type != "schedule":
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Field 'parameters' is only supported for schedule triggers.",
        )
    try:
        workflow = Workflow.model_validate(rec.data)
    except Exception as exc:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Workflow data is invalid: {exc}",
        ) from exc

    trigger_info: dict[str, Any] | None = None
    if not has_activation_trigger(workflow):
        try:
            workflow, trigger_info = add_activation_trigger(
                workflow,
                trigger_type,
                parameters=raw_parameters,
            )
        except ValueError as exc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                str(exc),
            ) from exc
        workflow = validate_workflow_payload(
            workflow.model_dump(mode="json"),
            db=db,
            workspace_id=rec.workspace_id,
            user_id=user.id,
        )
        _validate_webhook_paths(workflow, db, exclude_id=rec.id)
        _validate_activation_triggers(workflow)

        new_version = rec.version + 1
        workflow.version = new_version
        latest_data = workflow.model_dump(mode="json")
        existing_static = (rec.data or {}).get("static_data")
        if isinstance(existing_static, dict) and existing_static:
            latest_data["static_data"] = existing_static
        ver_id = f"ver_{uuid.uuid4().hex[:12]}"
        db.add(WorkflowVersionRecord(
            id=ver_id,
            workflow_id=rec.id,
            version=new_version,
            data=latest_data,
            user_id=user.id,
            is_active=True,
        ))
        db.query(WorkflowVersionRecord).filter(
            WorkflowVersionRecord.workflow_id == rec.id,
            WorkflowVersionRecord.version != new_version,
        ).update({"is_active": False})
        rec.name = workflow.name
        rec.description = workflow.settings.get("description", "")
        rec.version = new_version
        rec.data = latest_data
        from app.services.connector_installations import sync_workflow_dependencies

        sync_workflow_dependencies(db, rec.id, latest_data, rec.workspace_id)

    _set_active_impl(db, rec, user, True)
    if trigger_info is not None:
        log_event(db, WORKFLOW_UPDATE, target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id)
    db.refresh(rec)
    return ok({
        "workflow": _to_dict(rec, get_permission(db, workflow_id, user) or "owner"),
        "trigger": trigger_info,
        "active": rec.active,
    }, meta={"version": rec.version})


@router.get("/{workflow_id}/upstream-fields")
def upstream_fields(
    workflow_id: str,
    node_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Typed, flattened output fields of every upstream node (Phase 5).

    Reads the most recent execution that produced results for this
    workflow and flattens the first main-output item per upstream node.
    """
    rec = get_workflow(db, workflow_id, user)
    uf = _uf_impl(db, rec.data or {}, node_id)
    upstream = uf["upstream_nodes"]
    outputs = uf["outputs"]
    if get_permission(db, workflow_id, user) not in ("owner", "edit"):
        # Execution outputs can contain secrets echoed by upstream APIs.
        # View-only collaborators must see shapes, never raw values.
        outputs = redact_sensitive(outputs)

    fields = []
    for nid in upstream:
        by_handle = outputs.get(nid) or {}
        items = []
        if isinstance(by_handle, dict):
            for h in ("main", "true", "false", "default", "0", "1", "success"):
                if by_handle.get(h):
                    items = by_handle[h]
                    break
            if not items:
                for val in by_handle.values():
                    if isinstance(val, list) and val:
                        items = val
                        break
        elif isinstance(by_handle, list):
            items = by_handle
        if not items:
            continue
        first = items[0]
        if isinstance(first, dict) and "json" in first and isinstance(first["json"], dict):
            first = first["json"]
        for f in _flatten_item(first):
            fields.append({"node_id": nid, **f})
    return ok({
        "node_id": node_id,
        "upstream_nodes": upstream,
        "fields": fields,
        "has_execution_data": bool(fields),
    })


def _latest_upstream_outputs(
    db: Session, wf_id: str, node_ids: list[str]
) -> dict[str, dict[str, list[Any]]]:
    """Cached first output item per upstream node.

    ExecutionStep.outputs is already capped by the executor, so field
    discovery never has to parse the full (potentially hundreds of MB)
    Execution.results document. Debug "run node" executions only contain the
    target node, so the newest execution may not have data for every upstream
    node; a per-node lookup keeps field discovery working after debug runs.
    """
    if not node_ids:
        return {}
    cache_key = (wf_id, tuple(sorted(set(node_ids))))
    latest_id = db.scalar(
        select(Execution.id)
        .where(Execution.workflow_id == wf_id)
        .order_by(Execution.started_at.desc(), Execution.id.desc())
        .limit(1)
    )
    cached = _UF_OUTPUTS_CACHE.get(cache_key)
    if cached is not None and cached[0] == latest_id:
        return cached[1]
    rows = db.execute(
        select(ExecutionStep.node_id, ExecutionStep.outputs)
        .join(Execution, Execution.id == ExecutionStep.execution_id)
        .where(
            Execution.workflow_id == wf_id,
            ExecutionStep.node_id.in_(cache_key[1]),
            ExecutionStep.outputs.is_not(None),
        )
        .distinct(ExecutionStep.node_id)
        .order_by(
            ExecutionStep.node_id,
            Execution.started_at.desc(),
            Execution.id.desc(),
            ExecutionStep.sequence_number.desc(),
        )
    ).all()
    outputs: dict[str, dict[str, list[Any]]] = {}
    for node_id, step_outputs in rows:
        if not isinstance(step_outputs, dict):
            continue
        node_out = outputs.setdefault(str(node_id), {})
        for handle, items in step_outputs.items():
            if handle in node_out or not isinstance(items, list) or not items:
                continue
            node_out[str(handle)] = [items[0]]
    if outputs:
        if len(_UF_OUTPUTS_CACHE) >= _UF_OUTPUTS_CACHE_MAX:
            _UF_OUTPUTS_CACHE.pop(next(iter(_UF_OUTPUTS_CACHE)))
        _UF_OUTPUTS_CACHE[cache_key] = (latest_id, outputs)
    return outputs


def _uf_impl(db: Session, workflow_data: dict, node_id: str) -> dict:
    """Shared implementation returning upstream ids + latest outputs."""
    conns = (workflow_data or {}).get("connections", [])
    incoming: dict[str, list[str]] = {}
    for c in conns:
        incoming.setdefault(c.get("target"), []).append(c.get("source"))
    stack, seen = [node_id], []
    while stack:
        cur = stack.pop()
        for src in incoming.get(cur, []):
            if src not in seen:
                seen.append(src)
                stack.append(src)
    upstream = list(reversed(seen))

    wf_id = workflow_data.get("id")
    outputs = _latest_upstream_outputs(db, wf_id, upstream) if wf_id else {}
    return {"upstream_nodes": upstream, "outputs": outputs}


def _flatten_item(item: Any, prefix: str = "", depth: int = 0) -> list[dict[str, Any]]:
    """Flatten one output item into typed leaf paths (depth-capped)."""
    out: list[dict[str, Any]] = []
    if depth > 6:
        return out
    if isinstance(item, dict):
        for key, val in item.items():
            path = f"{prefix}.{key}" if prefix else str(key)
            out.extend(_flatten_item(val, path, depth + 1))
    elif isinstance(item, list):
        for i, val in enumerate(item[:5]):
            out.extend(_flatten_item(val, f"{prefix}[{i}]", depth + 1))
    else:
        sample = item if isinstance(item, (str, int, float, bool)) else None
        tname = "null" if item is None else type(item).__name__
        out.append({"path": prefix or "(root)", "type": tname, "sample": sample})
    return out


class PreviewExpressionRequest(BaseModel):
    expression: str
    node_id: str


@router.post("/{workflow_id}/preview-expression")
def preview_expression(
    workflow_id: str,
    body: PreviewExpressionRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Resolve one expression against the latest upstream context.

    Returns the resolved value + detected type; ``missing`` is True when
    the expression still contains unresolved {{ ... }} placeholders after
    resolution (i.e. a referenced field doesn't exist upstream).
    Secret env values are never included in the preview context.
    """
    rec = get_workflow(db, workflow_id, user)

    uf = _uf_impl(db, rec.data or {}, body.node_id)
    if get_permission(db, workflow_id, user) not in ("owner", "edit"):
        # Preview is an evaluation surface: without redaction a view-only
        # collaborator could read any secret present in the latest outputs.
        uf = {**uf, "outputs": redact_sensitive(uf.get("outputs") or {})}
    node_ctx: dict[str, Any] = {}
    json_first: dict[str, Any] | None = None
    workflow_data = rec.data or {}
    node_name_map = build_node_name_map(workflow_data.get("nodes") or [])
    direct_parents = [
        c.get("source")
        for c in (workflow_data.get("connections") or [])
        if isinstance(c, dict) and c.get("target") == body.node_id and c.get("source")
    ]
    direct_set = set(direct_parents)

    def _extract_first_item(nid: str) -> Any | None:
        by_handle = uf["outputs"].get(nid) or {}
        items = []
        if isinstance(by_handle, dict):
            for h in ("main", "true", "false", "default", "0", "1", "success"):
                if by_handle.get(h):
                    items = by_handle[h]
                    break
            if not items:
                for val in by_handle.values():
                    if isinstance(val, list) and val:
                        items = val
                        break
        elif isinstance(by_handle, list):
            items = by_handle
        if not items or not isinstance(items, list):
            return None
        first_item = items[0]
        if isinstance(first_item, dict) and "json" in first_item and isinstance(first_item["json"], dict):
            first_item = first_item["json"]
        return first_item

    for nid in uf["upstream_nodes"]:
        first_item = _extract_first_item(nid)
        if first_item is not None:
            node_ctx[nid] = {"json": first_item}

    # Pick $json from direct incoming parents first (preferring non-empty payloads over {} triggers),
    # then nearest ancestor with non-empty data, then any upstream item.
    ordered_candidates = direct_parents + [n for n in reversed(uf["upstream_nodes"]) if n not in direct_set]
    for nid in ordered_candidates:
        if not nid:
            continue
        item = (node_ctx.get(str(nid)) or {}).get("json")
        if item is None:
            continue
        if json_first is None:
            json_first = item
        if isinstance(item, dict) and len(item) > 0:
            json_first = item
            break
        if not isinstance(item, dict):
            json_first = item
            break

    # Also populate alias keys in node_ctx so $node['Login Api'] or $node.Login Api works directly
    for alias, target_nid in node_name_map.items():
        if target_nid in node_ctx and alias not in node_ctx:
            node_ctx[alias] = node_ctx[target_nid]

    context: dict[str, Any] = {
        "$json": json_first or {},
        "$node": node_ctx,
        "$env": _non_secret_env(db, rec.workspace_id, user),
        "$workflow": {"id": workflow_id},
        "$execution": {"id": "preview"},
        "$now": datetime.now(UTC).isoformat(),
        "_node_name_map": node_name_map,
    }

    value = resolve_expression(body.expression, context)
    rendered = str(value)
    missing = "{{" in rendered and "}}" in rendered
    vtype = (
        "null" if value is None
        else "boolean" if isinstance(value, bool)
        else "number" if isinstance(value, (int, float))
        else "string" if isinstance(value, str)
        else "array" if isinstance(value, list)
        else "object" if isinstance(value, dict)
        else "unknown"
    )
    return ok({
        "expression": body.expression,
        "value": None if missing else value,
        "rendered": rendered,
        "type": vtype,
        "missing": missing,
    })


def _non_secret_env(db: Session, workspace_id: str | None, user: User) -> dict[str, str]:
    """Env var values excluding secrets (never expose secrets anywhere)."""
    from sqlalchemy import select

    from app.api.workspaces import _require_ws_member

    from app.models import Environment

    if not workspace_id:
        return {}
    try:
        if not _require_ws_member(db, workspace_id, user):
            return {}
        from app.environments import decrypt_env_value

        rows = db.execute(
            select(Environment).where(Environment.workspace_id == workspace_id)
        ).scalars().all()
        return {
            r.key: decrypt_env_value(r.value)
            for r in rows
            if not r.is_secret  # secrets excluded entirely (Phase 5)
        }
    except Exception:
        return {}


@router.get("/{workflow_id}/expression-context")
def expression_context(
    workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    """Autocomplete context for the expression editor (Phase 40).

    Exposes variable metadata and node names — NEVER secret values. Env
    var keys are included only when the workflow belongs to a workspace
    the user can read.
    """
    rec = get_workflow(db, workflow_id, user)

    variables = [
        {"name": "$json", "description": "First input item of this node", "example": "{{ $json.field }}"},
        {"name": "$node.<id>.json", "description": "Output of a specific node (dot path or [\"Name\"])", "example": '{{ $node["My Node"].json.value }}'},
        {"name": "$execution.id", "description": "Current execution id", "example": "{{ $execution.id }}"},
        {"name": "$workflow.id", "description": "Workflow id", "example": "{{ $workflow.id }}"},
        {"name": "$now", "description": "Current ISO timestamp", "example": "{{ $now }}"},
        {"name": "$cred.<type>.<field>", "description": "Resolved credential values", "example": "{{ $cred.http.api_key }}"},
    ]

    env_keys = []
    if rec.workspace_id:
        from app.api.workspaces import _require_ws_member
        from sqlalchemy import select

        from app.models import Environment

        try:
            if not _require_ws_member(db, rec.workspace_id, user):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found.")
            rows = db.execute(
                select(Environment.key).where(Environment.workspace_id == rec.workspace_id)
            ).scalars().all()
            env_keys = sorted(rows)
        except HTTPException:
            env_keys = []

    nodes = [
        {
            "id": n.get("id"),
            "type": n.get("type"),
            "name": n.get("id"),
        }
        for n in (rec.data or {}).get("nodes", [])
    ]

    return ok({
        "variables": variables,
        "env_keys": env_keys,
        "env_example": '{{ $env.KEY }}',
        "nodes": nodes,
        "pipes": [
            "upper", "lower", "trim", "length", "default(fallback)",
            "int", "float", "bool", "round(n)", "abs",
            "json", "parse_json", "split(sep)", "join(sep)",
            "first", "last", "reverse", "unique", "keys", "values",
            "typeof", "contains(x)", "replace(a,b)",
            "slugify", "url_encode", "base64_encode", "base64_decode",
            "sha256", "format_date(fmt)",
        ],
    })


@router.delete("/{workflow_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_workflow(workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> None:
    """Soft-delete a workflow (owner only).

    The row is marked `deleted_at` and deactivated so it vanishes from
    every access path, but the record (plus versions and execution
    history) stays in the database for auditability — executions store
    their own workflow snapshot, so history remains inspectable by the
    owner. Shares are removed (they grant access to a dead workflow;
    the share schema cascades on delete). Trigger registrations are
    reconciled by sync_webhooks. The audit trail records the delete.
    """
    if not is_owner(db, workflow_id, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    rec = db.get(WorkflowRecord, workflow_id)
    assert rec is not None
    rec.deleted_at = datetime.now(timezone.utc)
    rec.active = False
    for share in db.scalars(
        select(WorkflowShare).where(WorkflowShare.workflow_id == workflow_id)
    ).all():
        db.delete(share)
    # Remove this workflow's trigger rows in the same transaction as the
    # soft delete. The global reconciliation below can then safely reconcile
    # unrelated workflows without leaving a deleted workflow's callback alive.
    for trigger_model in (WebhookTrigger, ScheduleTrigger, PollingTrigger):
        db.execute(
            delete(trigger_model).where(trigger_model.workflow_id == workflow_id)
        )
    from app.services.connector_installations import remove_workflow_dependencies

    remove_workflow_dependencies(db, workflow_id)
    db.commit()
    log_event(db, WORKFLOW_DELETE, target_type=SHARE_TARGET, target_id=workflow_id, user_id=user.id)
    try:
        _sync_triggers(db)
    except Exception:
        # The deleted workflow's own triggers are already gone. A malformed
        # unrelated workflow must not turn a successful delete into a 500.
        logger.exception("trigger reconciliation failed after workflow delete id=%s", workflow_id)


class ShareRequest(BaseModel):
    email: EmailStr
    permission: str = Field(default=PERMISSION_VIEW, pattern="^(view|edit)$")


class ShareUpdateRequest(BaseModel):
    permission: str = Field(pattern="^(view|edit)$")


@router.get("/{workflow_id}/shares")
def list_shares(workflow_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    get_workflow(db, workflow_id, user, require_edit=True)
    shares = WorkflowRepository(db).list_shares(workflow_id)
    user_ids = {s.user_id for s in shares}
    users_map = {}
    if user_ids:
        users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
        users_map = {u.id: u.email for u in users}
    return ok([
        {
            "user_id": s.user_id,
            "email": users_map.get(s.user_id, "?"),
            "permission": s.permission,
        }
        for s in shares
    ])


@router.post("/{workflow_id}/shares", status_code=status.HTTP_201_CREATED)
def share_workflow(
    workflow_id: str, body: ShareRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)
) -> dict:
    if not is_owner(db, workflow_id, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    target = db.scalar(select(User).where(User.email == body.email.lower()))
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No account with that email.")
    if target.id == user.id:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "You already own this workflow.")
    owner_tenant = tenant_for_user(db, user)
    target_tenant = tenant_for_user(db, target)
    if owner_tenant is not None and (
        target_tenant is None or target_tenant.id != owner_tenant.id
    ):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Workflows can only be shared with users in the same tenant.",
        )
    existing = db.scalar(
        select(WorkflowShare).where(
            WorkflowShare.workflow_id == workflow_id,
            WorkflowShare.user_id == target.id,
        )
    )
    if existing is not None:
        existing.permission = body.permission
    else:
        db.add(WorkflowShare(workflow_id=workflow_id, user_id=target.id, permission=body.permission))
    db.commit()
    log_event(
        db, WORKFLOW_SHARE, target_type=SHARE_TARGET, target_id=workflow_id, user_id=user.id,
        detail={"email": body.email.lower(), "permission": body.permission},
    )
    return ok({"user_id": target.id, "email": target.email, "permission": body.permission})


@router.patch("/{workflow_id}/shares/{share_user_id}")
def update_share(
    workflow_id: str,
    share_user_id: int,
    body: ShareUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not is_owner(db, workflow_id, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    share = db.scalar(
        select(WorkflowShare).where(
            WorkflowShare.workflow_id == workflow_id,
            WorkflowShare.user_id == share_user_id,
        )
    )
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found.")
    share.permission = body.permission
    db.commit()
    target = db.get(User, share_user_id)
    log_event(
        db, WORKFLOW_SHARE, target_type=SHARE_TARGET, target_id=workflow_id, user_id=user.id,
        detail={"email": target.email if target else str(share_user_id), "permission": body.permission},
    )
    return ok({"user_id": share_user_id, "email": target.email if target else "?", "permission": body.permission})


@router.delete("/{workflow_id}/shares/{share_user_id}", status_code=status.HTTP_204_NO_CONTENT)
def unshare_workflow(
    workflow_id: str,
    share_user_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    if not is_owner(db, workflow_id, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    share = db.scalar(
        select(WorkflowShare).where(
            WorkflowShare.workflow_id == workflow_id,
            WorkflowShare.user_id == share_user_id,
        )
    )
    if share is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Share not found.")
    db.delete(share)
    db.commit()


@router.get("/{workflow_id}/versions")
def list_versions(
    workflow_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List all workflow versions with metadata."""
    if not is_owner(db, workflow_id, user) and get_permission(db, workflow_id, user) != "edit":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    records = WorkflowRepository(db).list_versions(workflow_id)
    user_ids = {rec.user_id for rec in records if rec.user_id}
    users_map = {}
    if user_ids:
        users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
        users_map = {u.id: u.email for u in users}

    return ok([
        {
            "id": rec.id,
            "version": rec.version,
            "name": rec.data.get("name", rec.workflow_id) if isinstance(rec.data, dict) else rec.workflow_id,
            "updated_at": rec.created_at,
            "changed_by": rec.user_id,
            "author_email": users_map.get(rec.user_id, f"User #{rec.user_id}"),
            "author_name": users_map.get(rec.user_id, f"User #{rec.user_id}").split("@")[0],
            "is_active": rec.is_active,
            "node_count": len(rec.data.get("nodes", [])) if isinstance(rec.data, dict) else 0,
        }
        for rec in records
    ])


@router.get("/{workflow_id}/versions/{version_num}")
def get_version(
    workflow_id: str,
    version_num: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Fetch full snapshot data for a specific workflow version."""
    if not is_owner(db, workflow_id, user) and get_permission(db, workflow_id, user) != "edit":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    ver = WorkflowRepository(db).get_version(workflow_id, version_num)
    if ver is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Workflow version {version_num} not found.")

    author = db.scalar(select(User).where(User.id == ver.user_id)) if ver.user_id else None
    author_email = author.email if author else f"User #{ver.user_id}"
    return ok({
        "id": ver.id,
        "workflow_id": ver.workflow_id,
        "version": ver.version,
        "name": ver.data.get("name", ver.workflow_id) if isinstance(ver.data, dict) else ver.workflow_id,
        "updated_at": ver.created_at,
        "changed_by": ver.user_id,
        "author_email": author_email,
        "author_name": author_email.split("@")[0],
        "is_active": ver.is_active,
        "data": ver.data,
    })


@router.get("/{workflow_id}/activation-history")
def get_activation_history(
    workflow_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Retrieve activation and deactivation timeline events for this workflow."""
    if get_permission(db, workflow_id, user) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
    repo = WorkflowRepository(db)
    rec = repo.get(workflow_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")

    events = repo.list_activation_events(workflow_id)

    user_ids = {e.user_id for e in events if e.user_id}
    users_map = {}
    if user_ids:
        users = db.scalars(select(User).where(User.id.in_(user_ids))).all()
        users_map = {u.id: u.email for u in users}

    versions = repo.list_versions(workflow_id)

    timeline = []
    for ev in events:
        is_activate = ev.action == WORKFLOW_ACTIVATE
        matched_ver = None
        for v in versions:
            if v.created_at <= ev.created_at:
                matched_ver = v.version
                break
        if matched_ver is None and versions:
            matched_ver = versions[-1].version

        author_email = users_map.get(ev.user_id, f"User #{ev.user_id}") if ev.user_id is not None else "System"
        timeline.append({
            "id": str(ev.id),
            "action": "activated" if is_activate else "deactivated",
            "is_active": is_activate,
            "version": matched_ver or rec.version,
            "created_at": ev.created_at,
            "user_id": ev.user_id,
            "user_email": author_email,
            "user_name": author_email.split("@")[0],
        })

    if not timeline:
        author = db.scalar(select(User).where(User.id == rec.user_id)) if rec.user_id else None
        author_email = author.email if author else f"User #{rec.user_id}"
        timeline.append({
            "id": f"curr_{rec.id}",
            "action": "activated" if rec.active else "deactivated",
            "is_active": rec.active,
            "version": rec.version,
            "created_at": rec.updated_at or rec.created_at,
            "user_id": rec.user_id,
            "user_email": author_email,
            "user_name": author_email.split("@")[0],
        })

    return ok(timeline)


@router.post("/{workflow_id}/rollback")
def rollback_workflow(
    workflow_id: str,
    body: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Rollback workflow to a previous version."""
    target_version = body.get("version")
    if target_version is None:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Field 'version' is required.",
        )
    # Get the target version's record
    ver = db.scalar(
        select(WorkflowVersionRecord).where(
            WorkflowVersionRecord.workflow_id == workflow_id,
            WorkflowVersionRecord.version == target_version,
        )
    )
    if ver is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Workflow version {target_version} not found.",
        )
    # Permission-scoped (owner/edit; deleted workflows are invisible):
    # this also keeps rollback from resurrecting a deleted workflow.
    # Lock the row so concurrent saves cannot allocate the same version.
    rec = get_workflow(db, workflow_id, user, require_edit=True, for_update=True)
    new_version = rec.version + 1
    rolled_back_data = dict(ver.data or {})
    rolled_back_data["version"] = new_version
    # Immutable snapshot of the rolled-back version
    ver_id = f"ver_{uuid.uuid4().hex[:12]}"
    db.add(WorkflowVersionRecord(
        id=ver_id,
        workflow_id=workflow_id,
        version=new_version,
        data=rolled_back_data,
        user_id=user.id,
        is_active=True,
    ))
    db.query(WorkflowVersionRecord).filter(
        WorkflowVersionRecord.workflow_id == workflow_id,
        WorkflowVersionRecord.version != new_version,
    ).update({"is_active": False})
    # Update the mutable latest record in place (workflows.id is the PK)
    rec.name = ver.data.get("name", "")
    rec.description = rolled_back_data.get("settings", {}).get("description", "")
    rec.version = new_version
    existing_static = (rec.data or {}).get("static_data")
    if isinstance(existing_static, dict) and existing_static:
        rolled_back_data["static_data"] = existing_static
    try:
        rolled_back_workflow = Workflow.model_validate(rolled_back_data)
        deactivated_for_missing_trigger = (
            rec.active and not has_activation_trigger(rolled_back_workflow)
        )
    except Exception:
        deactivated_for_missing_trigger = False
    if deactivated_for_missing_trigger:
        rec.active = False
    rec.data = rolled_back_data
    from app.services.connector_installations import sync_workflow_dependencies

    sync_workflow_dependencies(db, rec.id, rolled_back_data, rec.workspace_id)
    db.commit()
    db.refresh(rec)
    log_event(db, WORKFLOW_UPDATE, target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id)
    if deactivated_for_missing_trigger:
        log_event(
            db, WORKFLOW_DEACTIVATE,
            target_type=SHARE_TARGET, target_id=rec.id, user_id=user.id,
        )
    _sync_triggers(db)
    return ok(
        _to_dict(rec, get_permission(db, workflow_id, user) or "edit"),
        meta={
            "version_id": ver_id,
            "version": new_version,
            "deactivated_for_missing_trigger": deactivated_for_missing_trigger,
        },
    )


@router.get("/{workflow_id}/auth-state")
def get_workflow_auth_state(
    workflow_id: str,
    provider: str = "",
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get live stored authentication credentials/status for a workflow."""
    rec = get_workflow(db, workflow_id, user, require_edit=False)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")

    from app.auth_state.service import get_state
    from app.auth_state.adapter import canonical_provider, is_expired, normalize_expires_at

    c_provider = canonical_provider(provider) if provider else ""

    if c_provider:
        state = get_state(db, workflow_id, c_provider)
        if state:
            epoch = normalize_expires_at(state.get("expires_at"))
            valid = not is_expired(epoch)
            raw_token = state.get("access_token") or ""
            raw_type = state.get("token_type") or "Bearer"
            masked = f"{raw_token[:8]}...••••••••" if len(raw_token) > 8 else "••••••••••••" if raw_token else None
            return ok({
                "workflow_id": workflow_id,
                "provider": c_provider,
                "is_valid": valid,
                "status": "VALID" if valid else "EXPIRED",
                "access_token_masked": masked,
                "has_refresh_token": bool(state.get("refresh_token")),
                "expires_at": datetime.fromtimestamp(epoch, UTC).isoformat() if epoch else None,
                "token_type": raw_type,
            })
        return ok({
            "workflow_id": workflow_id,
            "provider": c_provider,
            "is_valid": False,
            "status": "MISSING",
            "access_token_masked": None,
            "has_refresh_token": False,
            "expires_at": None,
        })

    # If no provider given, look up all active auth states for this workflow
    from app.models.workflow_auth import WorkflowAuthState
    rows = db.query(WorkflowAuthState).filter(WorkflowAuthState.workflow_id == workflow_id).all()
    results = []
    for r in rows:
        st = get_state(db, workflow_id, r.provider)
        if st:
            ep = normalize_expires_at(st.get("expires_at"))
            v = not is_expired(ep)
            tok = st.get("access_token") or ""
            results.append({
                "provider": r.provider,
                "is_valid": v,
                "status": "VALID" if v else "EXPIRED",
                "access_token_masked": f"{tok[:8]}...••••••••" if len(tok) > 8 else "••••••••••••",
                "has_refresh_token": bool(st.get("refresh_token")),
                "expires_at": datetime.fromtimestamp(ep, UTC).isoformat() if ep else None,
            })
    return ok({"workflow_id": workflow_id, "states": results})


@router.post("/{workflow_id}/auth-state/refresh")
async def refresh_workflow_auth_state(
    workflow_id: str,
    provider: str = "",
    force: bool = True,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Manually trigger token refresh for a workflow provider using stored refresh token."""
    rec = get_workflow(db, workflow_id, user, require_edit=True)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")

    from app.auth_state.service import get_state, locked_refresh
    from app.auth_state.adapter import canonical_provider, refresh_bundle, is_expired, normalize_expires_at
    from app.engine.errors import NodeExecutionError

    c_provider = canonical_provider(provider) if provider else ""
    if not c_provider:
        from app.models.workflow_auth import WorkflowAuthState
        first_state = db.query(WorkflowAuthState).filter(WorkflowAuthState.workflow_id == workflow_id).first()
        if first_state:
            c_provider = first_state.provider
        else:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Provider is required for token refresh.")

    state = get_state(db, workflow_id, c_provider)
    if not state:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"No stored credentials found for provider '{c_provider}' in this workflow. Please run Login API first.",
        )

    if not state.get("refresh_token"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            f"No refresh token available for provider '{c_provider}'. Initial login or re-authentication required.",
        )

    async def _do_refresh(bundle: dict[str, Any]) -> dict[str, Any]:
        return await refresh_bundle(c_provider, bundle)

    try:
        fresh = await locked_refresh(db, workflow_id, c_provider, _do_refresh, force=force)
    except NodeExecutionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Token refresh failed: {exc.message}") from exc
    except Exception as exc:
        logger.error("Token refresh failed for workflow %s (%s): %s", workflow_id, c_provider, exc)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Token refresh failed.") from exc

    if not fresh:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Could not refresh credentials.")

    epoch = normalize_expires_at(fresh.get("expires_at"))
    valid = not is_expired(epoch)
    raw_token = fresh.get("access_token") or ""
    raw_type = fresh.get("token_type") or "Bearer"
    masked = f"{raw_token[:8]}...••••••••" if len(raw_token) > 8 else "••••••••••••" if raw_token else None

    return ok({
        "workflow_id": workflow_id,
        "provider": c_provider,
        "is_valid": valid,
        "status": "REFRESHED" if valid else "EXPIRED",
        "access_token_masked": masked,
        "has_refresh_token": bool(fresh.get("refresh_token")),
        "expires_at": datetime.fromtimestamp(epoch, UTC).isoformat() if epoch else None,
        "token_type": raw_type,
        "message": "Token refreshed successfully.",
    })

