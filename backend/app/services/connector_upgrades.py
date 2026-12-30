"""Asynchronous connector upgrade, migration and rollback orchestration.

An upgrade is a durable 12-step state machine persisted in
``connector_upgrade_requests`` and processed by the shared job queue. The
installation's active version is only changed in the atomic activation step;
before that point the existing version (and existing workflow pins) remain
fully operational. Failures restore any staged configuration and record
diagnostics + rollback history.
"""

from __future__ import annotations

import copy
import inspect
import logging
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import log_event
from app.config import get_settings
from app.connectors.versioning.diff import diff_connector_definitions, parse_definition
from app.connectors.versioning.migrations import (
    apply_migration_descriptors,
    run_registered_handler,
)
from app.connectors.versioning.semver import compare_versions, is_valid_semver, require_version
from app.engine.graph import build_graph, topological_sort, validate_graph
from app.models import (
    ConnectorInstallation,
    ConnectorMigrationHistory,
    ConnectorRelease,
    ConnectorRollbackHistory,
    ConnectorUpgradeRequest,
    ConnectorUserPreference,
    Credential,
    Organization,
    User,
    WorkflowRecord,
    WorkflowVersionRecord,
    Workspace,
)
from app.models.connector_lifecycle import (
    INSTALLATION_STATUS_ACTIVE,
    INSTALLATION_STATUS_UPGRADING,
    RELEASE_STATUS_ACTIVE,
    UPGRADE_ACTIVE_STATUSES,
    UPGRADE_STATUS_CANCELLED,
    UPGRADE_STATUS_COMPLETED,
    UPGRADE_STATUS_FAILED,
    UPGRADE_STATUS_QUEUED,
    UPGRADE_STATUS_ROLLED_BACK,
    UPGRADE_STATUS_RUNNING,
    UPGRADE_TERMINAL_STATUSES,
)
from app.schemas.workflow import Workflow
from app.security.crypto import CredentialDecryptionError, decrypt_text
from app.services.connector_errors import (
    ConnectorBreakingChangeError,
    ConnectorConflictError,
    ConnectorInstallationNotFoundError,
    ConnectorReleaseNotFoundError,
    ConnectorUpgradeInProgressError,
    ConnectorUpgradeNotFoundError,
    ConnectorValidationError,
)
from app.services.connector_installations import (
    connector_key_for_node_type,
    dependencies_for_workspace,
    node_type_map,
    utcnow,
    workspace_can_edit_connector,
)
from app.services.connector_locks import (
    advisory_xact_lock,
    release_processing_lock,
    try_acquire_processing_lock,
)
from app.services.connector_releases import (
    ensure_release_for_definition,
    get_release,
    load_release_instance,
    release_integrity_ok,
    release_to_dict,
)

logger = logging.getLogger("connector_upgrades")

UPGRADE_STEPS: tuple[tuple[str, str], ...] = (
    ("initialize", "Initialize upgrade request"),
    ("authorize", "Validate authorization"),
    ("dependencies", "Analyze dependencies"),
    ("workflow_impact", "Assess workflow impact"),
    ("configuration", "Validate configuration compatibility"),
    ("credentials", "Validate credentials and authentication"),
    ("snapshot", "Create configuration snapshot"),
    ("migrate", "Execute version-specific migrations"),
    ("health", "Validate connector health and functionality"),
    ("activate", "Atomically activate new version"),
    ("verify", "Verify post-upgrade state"),
    ("notify", "Completion notification"),
)
_STEP_INDEX = {key: index for index, (key, _label) in enumerate(UPGRADE_STEPS)}


class UpgradeFailure(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        *,
        details: dict[str, Any] | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}
        self.retryable = retryable


# ---------------------------------------------------------------------------
# Step/progress helpers
# ---------------------------------------------------------------------------


def new_steps() -> list[dict[str, Any]]:
    return [
        {"key": key, "label": label, "status": "pending", "started_at": None, "completed_at": None, "detail": None}
        for key, label in UPGRADE_STEPS
    ]


def _steps_for(request: ConnectorUpgradeRequest) -> list[dict[str, Any]]:
    steps = copy.deepcopy(request.steps_json or [])
    if not steps:
        return new_steps()
    known = {step.get("key") for step in steps}
    for key, label in UPGRADE_STEPS:
        if key not in known:
            steps.append(
                {"key": key, "label": label, "status": "pending", "started_at": None, "completed_at": None, "detail": None}
            )
    return steps


def _persist_steps(
    db: Session,
    request: ConnectorUpgradeRequest,
    steps: list[dict[str, Any]],
    *,
    current_step: str | None = None,
    progress: int | None = None,
) -> None:
    request.steps_json = steps
    if current_step is not None:
        request.current_step = current_step
    if progress is None:
        completed = sum(1 for step in steps if step.get("status") in ("completed", "skipped"))
        progress = int(round(completed * 100 / len(UPGRADE_STEPS)))
    request.progress = max(0, min(100, int(progress)))
    request.updated_at = utcnow()
    db.commit()


def _step_running(db: Session, request: ConnectorUpgradeRequest, key: str) -> list[dict[str, Any]]:
    steps = _steps_for(request)
    now = utcnow().isoformat()
    for step in steps:
        if step.get("key") == key:
            step["status"] = "running"
            step["started_at"] = step.get("started_at") or now
            step["detail"] = None
    _persist_steps(db, request, steps, current_step=key)
    return steps


def _step_complete(
    db: Session,
    request: ConnectorUpgradeRequest,
    key: str,
    detail: Any = None,
    *,
    status: str = "completed",
) -> list[dict[str, Any]]:
    steps = _steps_for(request)
    now = utcnow().isoformat()
    for step in steps:
        if step.get("key") == key:
            step["status"] = status
            step["completed_at"] = now if status in ("completed", "skipped", "failed") else step.get("completed_at")
            if detail is not None:
                step["detail"] = detail
    _persist_steps(db, request, steps, current_step=key)
    return steps


# ---------------------------------------------------------------------------
# Definition / node analysis helpers
# ---------------------------------------------------------------------------


def _release_definition(db: Session, connector_key: str, version: str) -> Any:
    release = get_release(db, connector_key, version)
    if release is None:
        release = ensure_release_for_definition(db, connector_key, version)
    if release is None:
        return None
    return parse_definition(release.definition_json)


def _all_node_types(definition: Any) -> set[str]:
    types: set[str] = set()
    for op in (definition.operations or {}).values():
        types.update(getattr(op, "node_types", None) or [])
    for trigger in (definition.triggers or {}).values():
        types.update(getattr(trigger, "node_types", None) or [])
    return types


def _required_parameters(op: Any) -> list[str]:
    schema = getattr(op, "input_schema", None) or {}
    required = schema.get("required") if isinstance(schema, dict) else None
    return [str(item) for item in required] if isinstance(required, list) else []


def _schema_properties(obj: Any) -> dict[str, Any]:
    schema = getattr(obj, "input_schema", None) or {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    return props if isinstance(props, dict) else {}


def analyze_node_configuration(
    *,
    node: dict[str, Any],
    connector_key: str,
    old_version: str,
    target_version: str,
    target_definition: Any,
    old_definition: Any,
    target_release: ConnectorRelease,
) -> dict[str, Any]:
    original_params = copy.deepcopy(node.get("parameters") or {})
    original_creds = copy.deepcopy(node.get("credentials") or {})
    if not isinstance(original_params, dict):
        original_params = {}
    if not isinstance(original_creds, dict):
        original_creds = {}
    params, creds, applied = apply_migration_descriptors(
        target_release.migrations_json or [],
        parameters=original_params,
        credentials=original_creds,
        operation=original_params.get("operation"),
    )
    issues: list[dict[str, Any]] = []
    node_type = str(node.get("type") or "")
    operation = params.get("operation")
    old_op = None
    new_op = None
    if operation:
        new_op = (target_definition.operations or {}).get(str(operation))
        old_op = (old_definition.operations or {}).get(str(original_params.get("operation") or operation)) if old_definition else None
        if new_op is None:
            issues.append(
                {
                    "code": "operation_removed",
                    "severity": "error",
                    "message": f"Operation '{operation}' does not exist in version {target_version}.",
                }
            )
        else:
            required = _required_parameters(new_op)
            for name in required:
                if name not in params or params.get(name) is None:
                    issues.append(
                        {
                            "code": "missing_required_parameter",
                            "severity": "error",
                            "parameter": name,
                            "message": f"Required parameter '{name}' is missing for operation '{operation}' in version {target_version}.",
                        }
                    )
            if old_op is not None:
                old_props = _schema_properties(old_op)
                new_props = _schema_properties(new_op)
                for prop in old_props:
                    if prop in new_props:
                        continue
                    value = params.get(prop)
                    if value not in (None, "", [], {}):
                        issues.append(
                            {
                                "code": "incompatible_parameter",
                                "severity": "error",
                                "parameter": prop,
                                "message": f"Parameter '{prop}' was removed in version {target_version} but is still configured.",
                            }
                        )
            credential_require = getattr(new_op, "credential_require", None)
            if credential_require and credential_require not in creds:
                issues.append(
                    {
                        "code": "missing_credential_binding",
                        "severity": "warning",
                        "message": f"Operation '{operation}' requires a '{credential_require}' credential binding.",
                    }
                )
            for bound_type, bound_id in creds.items():
                if bound_type not in (target_definition.credential_types or {}) and bound_id:
                    issues.append(
                        {
                            "code": "credential_type_removed",
                            "severity": "error",
                            "message": f"Credential type '{bound_type}' is not supported by version {target_version}.",
                        }
                    )
    else:
        old_types = _all_node_types(old_definition) if old_definition else set()
        new_types = _all_node_types(target_definition)
        if old_definition is not None and node_type in old_types and node_type not in new_types:
            issues.append(
                {
                    "code": "trigger_removed",
                    "severity": "error",
                    "message": f"Trigger/node type '{node_type}' was removed in version {target_version}.",
                }
            )
    for bound_type, bound_id in creds.items():
        if bound_id and bound_type not in (target_definition.credential_types or {}):
            message = f"Credential type '{bound_type}' is not supported by version {target_version}."
            if not any(issue.get("message") == message for issue in issues):
                issues.append({"code": "credential_type_removed", "severity": "error", "message": message})
    blocking = any(issue["severity"] == "error" for issue in issues)
    changed = params != original_params or creds != original_creds
    return {
        "node_id": str(node.get("id") or ""),
        "node_type": node_type,
        "connector_key": connector_key,
        "from_version": old_version,
        "to_version": target_version,
        "operation": str(operation) if operation else None,
        "changes": changed,
        "migrations_applied": [item.get("id") for item in applied],
        "applied_descriptors": applied,
        "status": "blocked" if blocking else ("migrated" if changed else "compatible"),
        "issues": issues,
        "new_parameters": params,
        "new_credentials": creds,
    }


def _validate_staged_workflow(data: dict[str, Any]) -> None:
    workflow = Workflow.model_validate(data)
    validate_graph(workflow, validate_params=False)
    topological_sort(build_graph(workflow))


def _workflow_records_for_installation(
    db: Session,
    installation: ConnectorInstallation,
    workflow_ids: list[str] | None = None,
) -> list[WorkflowRecord]:
    deps = dependencies_for_workspace(db, installation.workspace_id, installation.connector_key)
    if not deps:
        from app.services.connector_installations import backfill_connector_dependencies

        backfill_connector_dependencies(db, installation.connector_key)
        deps = dependencies_for_workspace(db, installation.workspace_id, installation.connector_key)
    dep_ids = {dep.workflow_id for dep in deps}
    if workflow_ids is not None:
        requested = [str(wid) for wid in workflow_ids]
        unrelated = [wid for wid in requested if wid not in dep_ids]
        if unrelated:
            raise ConnectorValidationError(
                "Workflow(s) do not depend on this connector: " + ", ".join(unrelated)
            )
    if not dep_ids:
        if workflow_ids is not None and workflow_ids:
            raise ConnectorValidationError(
                "Workflow(s) not found in this workspace: " + ", ".join(str(w) for w in workflow_ids)
            )
        return []
    records = list(
        db.scalars(
            select(WorkflowRecord).where(
                WorkflowRecord.deleted_at.is_(None),
                WorkflowRecord.id.in_(sorted(dep_ids)),
            )
        ).all()
    )
    if workflow_ids is not None:
        found = {record.id for record in records}
        missing = [str(wid) for wid in workflow_ids if str(wid) not in found]
        if missing:
            raise ConnectorValidationError(
                "Workflow(s) not found in this workspace: " + ", ".join(missing)
            )
    return records


def _collect_credentials(
    db: Session,
    workflow_plans: list[dict[str, Any]],
    target_definition: Any,
) -> tuple[list[dict[str, Any]], bool]:
    referenced: dict[str, set[str]] = {}
    for plan in workflow_plans:
        for node in plan.get("node_impacts") or []:
            for cred_type, cred_id in (node.get("new_credentials") or {}).items():
                if cred_id:
                    referenced.setdefault(str(cred_id), set()).add(str(cred_type))
    checks: list[dict[str, Any]] = []
    blocking = False
    for credential_id in sorted(referenced):
        rec = db.get(Credential, credential_id)
        allowed_types = target_definition.credential_types or {}
        if rec is None:
            checks.append(
                {
                    "credential_id": credential_id,
                    "types": sorted(referenced[credential_id]),
                    "status": "missing",
                    "accessible": False,
                }
            )
            blocking = True
            continue
        if rec.type not in allowed_types:
            checks.append(
                {
                    "credential_id": credential_id,
                    "type": rec.type,
                    "status": "type_incompatible",
                    "accessible": True,
                }
            )
            blocking = True
            continue
        try:
            # Never retain or return the decrypted material.
            decrypt_text(rec.data)
            decrypt_ok = True
        except (CredentialDecryptionError, Exception):
            decrypt_ok = False
        status = "ok" if decrypt_ok else "decryption_failed"
        if not decrypt_ok:
            blocking = True
        checks.append(
            {
                "credential_id": credential_id,
                "type": rec.type,
                "owner_scope": rec.owner_scope,
                "workspace_id": rec.workspace_id,
                "status": status,
                "accessible": True,
                "last_test_ok": rec.last_test_ok,
            }
        )
    return checks, blocking


def preview_upgrade(
    db: Session,
    installation: ConnectorInstallation,
    *,
    target_version: str,
    migrate_workflows: bool = False,
    workflow_ids: list[str] | None = None,
    actor_user_id: int | None = None,
) -> dict[str, Any]:
    """Build the complete, side-effect-free upgrade impact assessment."""
    try:
        target_version = require_version(target_version)
    except ValueError as exc:
        raise ConnectorValidationError(str(exc)) from exc
    current_version = installation.active_version
    if target_version == current_version:
        raise ConnectorValidationError("Target version is already the installed version.")
    if compare_versions(target_version, current_version) <= 0:
        raise ConnectorValidationError(
            "Upgrade target must be newer than the installed version; use rollback for older versions."
        )
    target_release = get_release(db, installation.connector_key, target_version)
    if target_release is None:
        raise ConnectorReleaseNotFoundError(
            f"Connector release {installation.connector_key}@{target_version} was not found."
        )
    if target_release.status != RELEASE_STATUS_ACTIVE:
        raise ConnectorValidationError(
            f"Connector release {installation.connector_key}@{target_version} is {target_release.status} and cannot be selected for upgrade."
        )
    if not release_integrity_ok(target_release):
        raise ConnectorValidationError(
            f"Connector release {installation.connector_key}@{target_version} failed integrity verification."
        )
    current_release = get_release(db, installation.connector_key, current_version)
    if current_release is None:
        current_release = ensure_release_for_definition(db, installation.connector_key, current_version)
    old_definition = parse_definition(current_release.definition_json) if current_release else _release_definition(
        db, installation.connector_key, current_version
    )
    target_definition = parse_definition(target_release.definition_json)
    structural_diff = diff_connector_definitions(
        old_definition.model_dump(mode="json") if old_definition is not None else target_release.definition_json,
        target_release.definition_json,
    )
    declared_breaking = list(target_release.breaking_changes_json or [])
    detected_breaking = list(structural_diff.get("reasons") or [])
    compatibility = dict(target_release.compatibility_json or {})
    requires_acknowledgement = bool(
        declared_breaking
        or detected_breaking
        or compatibility.get("backward_compatible") is False
    )
    records = _workflow_records_for_installation(db, installation, workflow_ids)
    type_map = node_type_map()
    workflow_plans: list[dict[str, Any]] = []
    definition_cache: dict[str, Any] = {current_version: old_definition}
    for record in records:
        data = copy.deepcopy(record.data or {})
        raw_nodes = data.get("nodes") if isinstance(data, dict) else None
        nodes: list[Any] = raw_nodes if isinstance(raw_nodes, list) else []
        node_impacts: list[dict[str, Any]] = []
        changed_any = False
        blocked_any = False
        for index, node in enumerate(nodes):
            if not isinstance(node, dict):
                continue
            node_type = str(node.get("type") or "")
            key = type_map.get(node_type) or connector_key_for_node_type(
                node_type, str(node.get("connector_version") or "") or None
            )
            if key != installation.connector_key:
                continue
            node_version = str(node.get("connector_version") or "").strip() or current_version
            if node_version == target_version:
                continue
            if node_version not in definition_cache:
                definition_cache[node_version] = _release_definition(
                    db, installation.connector_key, node_version
                ) or old_definition
            impact = analyze_node_configuration(
                node=node,
                connector_key=installation.connector_key,
                old_version=node_version,
                target_version=target_version,
                target_definition=target_definition,
                old_definition=definition_cache.get(node_version),
                target_release=target_release,
            )
            node_impacts.append(impact)
            if impact["status"] == "blocked":
                blocked_any = True
            if impact["changes"] or impact["from_version"] != target_version:
                changed_any = True
            # Stage the transformed node in a copy; only committed when the
            # user explicitly asks to migrate workflows and activation runs.
            updated_node = dict(node)
            updated_node["parameters"] = impact["new_parameters"]
            updated_node["credentials"] = impact["new_credentials"]
            updated_node["connector_version"] = target_version
            nodes[index] = updated_node
        if not node_impacts:
            continue
        status = "blocked" if blocked_any else ("migratable" if changed_any else "compatible")
        staged_data: dict[str, Any] | None = None
        if not blocked_any:
            try:
                _validate_staged_workflow(data)
                staged_data = data
            except Exception as exc:
                blocked_any = True
                status = "blocked"
                for impact in node_impacts:
                    impact["issues"].append(
                        {
                            "code": "invalid_workflow_after_migration",
                            "severity": "error",
                            "message": f"Workflow graph/parameter validation failed after migration: {exc}",
                        }
                    )
        workflow_plans.append(
            {
                "workflow_id": record.id,
                "workflow_name": record.name,
                "active": bool(record.active),
                "workspace_id": record.workspace_id,
                "base_version": record.version,
                "status": status,
                "node_impacts": node_impacts,
                "new_data": staged_data,
            }
        )
    all_workflow_ids = [plan["workflow_id"] for plan in workflow_plans]
    selected_ids = (
        {str(wid) for wid in workflow_ids}
        if workflow_ids is not None
        else set(all_workflow_ids)
    )
    for plan in workflow_plans:
        plan["selected"] = plan["workflow_id"] in selected_ids
    selected_plans = [plan for plan in workflow_plans if plan["selected"]]
    credential_checks, credential_blocking = _collect_credentials(
        db, selected_plans, target_definition
    )
    workflow_ids_list = sorted(selected_ids & set(all_workflow_ids))
    blocked_count = sum(1 for plan in workflow_plans if plan["status"] == "blocked")
    selected_blocked_count = sum(1 for plan in selected_plans if plan["status"] == "blocked")
    migratable = selected_blocked_count == 0
    irreversible: list[dict[str, Any]] = []
    external: list[dict[str, Any]] = []
    for descriptor in target_release.migrations_json or []:
        if not isinstance(descriptor, dict):
            continue
        entry = {
            "id": descriptor.get("id"),
            "description": descriptor.get("description") or "",
            "reversible": bool(descriptor.get("reversible", True)),
            "external_side_effects": bool(descriptor.get("external_side_effects", False)),
        }
        if not entry["reversible"]:
            irreversible.append(entry)
        if entry["external_side_effects"]:
            external.append(entry)
    credential_blocking_effective = bool(migrate_workflows and credential_blocking)
    removed_operations = sorted(
        {
            impact["operation"]
            for plan in workflow_plans
            for impact in plan["node_impacts"]
            for issue in impact["issues"]
            if issue["code"] == "operation_removed" and impact.get("operation")
        }
    )
    return {
        "connector_key": installation.connector_key,
        "installation_id": installation.id,
        "workspace_id": installation.workspace_id,
        "from_version": current_version,
        "to_version": target_version,
        "target_release": release_to_dict(target_release),
        "declared_breaking_changes": declared_breaking,
        "detected_breaking_changes": detected_breaking,
        "structural_diff": structural_diff,
        "compatibility": compatibility,
        "requires_acknowledgement": requires_acknowledgement,
        "migrate_workflows": bool(migrate_workflows),
        "workflow_ids": workflow_ids_list,
        "migratable": migratable and not credential_blocking_effective,
        "workflow_blocked_count": blocked_count,
        "credential_checks": credential_checks,
        "credential_blocking": credential_blocking_effective,
        "irreversible_actions": irreversible,
        "external_side_effects": external,
        "removed_operations": removed_operations,
        "summary": {
            "workflow_count": len(workflow_plans),
            "affected_workflow_count": len(workflow_plans),
            "active_affected_workflow_count": sum(1 for plan in workflow_plans if plan["active"]),
            "migratable_workflow_count": sum(1 for plan in workflow_plans if plan["status"] != "blocked"),
            "blocked_workflow_count": blocked_count,
            "selected_workflow_count": len(selected_plans),
            "selected_migratable_workflow_count": sum(1 for plan in selected_plans if plan["status"] != "blocked"),
            "selected_blocked_workflow_count": selected_blocked_count,
            "removed_operation_count": len(removed_operations),
            "breaking_change_count": len(declared_breaking) + len(detected_breaking),
        },
        "selected_blocked_workflow_count": selected_blocked_count,
        "workflow_plans": workflow_plans,
        "workflow_impacts": [
            {
                "workflow_id": plan["workflow_id"],
                "workflow_name": plan["workflow_name"],
                "active": plan["active"],
                "selected": bool(plan.get("selected", True)),
                "status": plan["status"],
                "node_impacts": [
                    {
                        "node_id": impact["node_id"],
                        "node_type": impact["node_type"],
                        "from_version": impact["from_version"],
                        "to_version": impact["to_version"],
                        "operation": impact["operation"],
                        "status": impact["status"],
                        "changes": impact["changes"],
                        "migrations_applied": impact["migrations_applied"],
                        "issues": impact["issues"],
                    }
                    for impact in plan["node_impacts"]
                ],
            }
            for plan in workflow_plans
        ],
    }


def public_preview(preview: dict[str, Any]) -> dict[str, Any]:
    """Strip full staged workflow documents before returning an API payload."""
    payload = dict(preview)
    payload.pop("workflow_plans", None)
    return payload


# ---------------------------------------------------------------------------
# Queue dispatch helpers
# ---------------------------------------------------------------------------


def enqueue_upgrade_job(request: ConnectorUpgradeRequest) -> bool:
    from app.queue import get_queue

    job_id = f"cup_{request.id}_{request.attempts}"
    execution_id = f"connector-upgrade:{request.id}:{request.attempts}"
    payload = {
        "_job_type": "connector_upgrade",
        "upgrade_id": request.id,
        "attempt": request.attempts,
    }
    try:
        return bool(get_queue().enqueue(job_id, execution_id, payload))
    except Exception:
        logger.exception("could not enqueue connector upgrade job for %s", request.id)
        return False


# ---------------------------------------------------------------------------
# Request creation / retry / cancel
# ---------------------------------------------------------------------------


def create_upgrade_request(
    db: Session,
    installation: ConnectorInstallation,
    *,
    target_version: str,
    migrate_workflows: bool = False,
    workflow_ids: list[str] | None = None,
    acknowledge_breaking_changes: bool = False,
    requested_by: int | None = None,
    idempotency_key: str | None = None,
) -> tuple[ConnectorUpgradeRequest, bool]:
    """Create and enqueue an upgrade request; returns (request, created)."""
    advisory_xact_lock(db, "connector-installation", installation.id)
    db.refresh(installation)
    if idempotency_key:
        existing = db.scalar(
            select(ConnectorUpgradeRequest).where(
                ConnectorUpgradeRequest.installation_id == installation.id,
                ConnectorUpgradeRequest.idempotency_key == idempotency_key,
            )
        )
        if existing is not None:
            return existing, False
    active = db.scalar(
        select(ConnectorUpgradeRequest).where(
            ConnectorUpgradeRequest.installation_id == installation.id,
            ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
        )
    )
    if active is not None:
        raise ConnectorUpgradeInProgressError(
            "An upgrade is already in progress for this connector installation.",
            detail={"upgrade_id": active.id, "status": active.status},
        )
    preview = preview_upgrade(
        db,
        installation,
        target_version=target_version,
        migrate_workflows=migrate_workflows,
        workflow_ids=workflow_ids,
        actor_user_id=requested_by,
    )
    if migrate_workflows and not preview["migratable"]:
        reasons: list[str] = []
        if preview["workflow_blocked_count"]:
            reasons.append(f"{preview['workflow_blocked_count']} workflow(s) are not compatible")
        if preview["credential_blocking"]:
            reasons.append("one or more workflow credentials failed validation")
        raise ConnectorValidationError(
            "Workflow migration cannot proceed: " + "; ".join(reasons or ["incompatible configuration"]),
            detail={"preview": public_preview(preview)},
        )
    if preview["requires_acknowledgement"] and not acknowledge_breaking_changes:
        raise ConnectorBreakingChangeError(
            "This release contains breaking changes or compatibility risks. Review the impact assessment and explicitly acknowledge it to continue.",
            detail={"preview": public_preview(preview)},
        )
    settings = get_settings()
    now = utcnow()
    request = ConnectorUpgradeRequest(
        id=f"cupgrade_{uuid.uuid4().hex[:12]}",
        installation_id=installation.id,
        organization_id=installation.organization_id,
        workspace_id=installation.workspace_id,
        connector_key=installation.connector_key,
        from_version=installation.active_version,
        to_version=preview["to_version"],
        status=UPGRADE_STATUS_QUEUED,
        current_step=None,
        progress=0,
        steps_json=new_steps(),
        impact_json=preview,
        migrate_workflows=bool(migrate_workflows),
        workflow_ids_json=(
            preview["workflow_ids"] if (migrate_workflows or workflow_ids is not None) else None
        ),
        acknowledge_breaking_changes=bool(acknowledge_breaking_changes),
        idempotency_key=(idempotency_key or None),
        active_key=installation.id,
        requested_by=requested_by,
        attempts=0,
        max_attempts=int(getattr(settings, "connector_upgrade_max_attempts", 3) or 3),
        timeout_at=now + timedelta(seconds=int(getattr(settings, "connector_upgrade_timeout_seconds", 300) or 300)),
        next_attempt_at=None,
        queued_at=now,
        created_at=now,
        updated_at=now,
    )
    installation.status = INSTALLATION_STATUS_UPGRADING
    installation.updated_at = now
    db.add(request)
    db.commit()
    db.refresh(request)
    enqueue_upgrade_job(request)
    try:
        log_event(
            db,
            "connector.upgrade_requested",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=requested_by,
            detail={
                "upgrade_id": request.id,
                "connector_key": request.connector_key,
                "from_version": request.from_version,
                "to_version": request.to_version,
                "migrate_workflows": request.migrate_workflows,
            },
        )
    except Exception:
        logger.exception("audit write failed for connector upgrade request %s", request.id)
    return request, True


def get_upgrade_request(db: Session, upgrade_id: str) -> ConnectorUpgradeRequest:
    request = db.get(ConnectorUpgradeRequest, upgrade_id)
    if request is None:
        raise ConnectorUpgradeNotFoundError("Connector upgrade request not found.")
    return request


def retry_upgrade_request(
    db: Session,
    request: ConnectorUpgradeRequest,
    *,
    actor_id: int | None,
) -> ConnectorUpgradeRequest:
    advisory_xact_lock(db, "connector-installation", request.installation_id)
    db.refresh(request)
    if request.status not in (UPGRADE_STATUS_FAILED, UPGRADE_STATUS_ROLLED_BACK):
        raise ConnectorConflictError("Only failed or rolled-back upgrades can be retried.")
    installation = db.get(ConnectorInstallation, request.installation_id)
    if installation is None:
        raise ConnectorInstallationNotFoundError("Connector installation not found.")
    active = db.scalar(
        select(ConnectorUpgradeRequest).where(
            ConnectorUpgradeRequest.installation_id == installation.id,
            ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
        )
    )
    if active is not None:
        raise ConnectorUpgradeInProgressError(
            "An upgrade is already in progress for this connector installation.",
            detail={"upgrade_id": active.id},
        )
    if installation.active_version != request.from_version:
        raise ConnectorConflictError(
            f"Installation is now on version {installation.active_version}; start a new upgrade instead."
        )
    now = utcnow()
    settings = get_settings()
    request.status = UPGRADE_STATUS_QUEUED
    request.current_step = None
    request.progress = 0
    request.steps_json = new_steps()
    request.error_json = None
    request.snapshot_json = None
    request.snapshot_summary_json = None
    request.staged_json = None
    request.active_key = installation.id
    request.attempts = int(request.attempts or 0) + 1
    request.next_attempt_at = None
    request.timeout_at = now + timedelta(seconds=int(getattr(settings, "connector_upgrade_timeout_seconds", 300) or 300))
    request.updated_at = now
    installation.status = INSTALLATION_STATUS_UPGRADING
    installation.updated_at = now
    db.commit()
    db.refresh(request)
    enqueue_upgrade_job(request)
    try:
        log_event(
            db,
            "connector.upgrade_retried",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=actor_id,
            detail={"upgrade_id": request.id, "attempt": request.attempts},
        )
    except Exception:
        logger.exception("audit write failed for connector upgrade retry %s", request.id)
    return request


def cancel_upgrade_request(
    db: Session,
    request: ConnectorUpgradeRequest,
    *,
    actor_id: int | None,
) -> ConnectorUpgradeRequest:
    advisory_xact_lock(db, "connector-installation", request.installation_id)
    db.refresh(request)
    if request.status != UPGRADE_STATUS_QUEUED:
        raise ConnectorConflictError("Only queued upgrade requests can be cancelled.")
    installation = db.get(ConnectorInstallation, request.installation_id)
    now = utcnow()
    request.status = UPGRADE_STATUS_CANCELLED
    request.active_key = None
    request.completed_at = now
    request.updated_at = now
    request.error_json = {"code": "CANCELLED", "message": "Upgrade cancelled before processing."}
    if installation is not None and installation.active_version == request.from_version:
        installation.status = INSTALLATION_STATUS_ACTIVE
        installation.updated_at = now
    db.commit()
    try:
        log_event(
            db,
            "connector.upgrade_cancelled",
            target_type="connector_installation",
            target_id=request.installation_id,
            user_id=actor_id,
            detail={"upgrade_id": request.id},
        )
    except Exception:
        logger.exception("audit write failed for connector upgrade cancel %s", request.id)
    return request


# ---------------------------------------------------------------------------
# Workflow version application/restoration helpers
# ---------------------------------------------------------------------------


def apply_workflow_data_change(
    db: Session,
    record: WorkflowRecord,
    new_data: dict[str, Any],
    *,
    user_id: int | None,
    reason: str,
) -> int:
    """Persist a new immutable workflow version with updated connector pins."""
    from app.services.connector_installations import sync_workflow_dependencies

    new_version = int(record.version or 0) + 1
    data = copy.deepcopy(new_data or {})
    data["version"] = new_version
    existing_static = (record.data or {}).get("static_data")
    if isinstance(existing_static, dict) and existing_static and "static_data" not in data:
        data["static_data"] = existing_static
    db.add(
        WorkflowVersionRecord(
            id=f"ver_{uuid.uuid4().hex[:12]}",
            workflow_id=record.id,
            workspace_id=record.workspace_id,
            version=new_version,
            data=data,
            user_id=user_id or record.user_id,
            is_active=True,
        )
    )
    db.query(WorkflowVersionRecord).filter(
        WorkflowVersionRecord.workflow_id == record.id,
        WorkflowVersionRecord.version != new_version,
    ).update({"is_active": False})
    record.version = new_version
    record.name = data.get("name", record.name)
    record.description = (data.get("settings") or {}).get("description", record.description)
    record.data = data
    record.updated_at = utcnow()
    sync_workflow_dependencies(db, record.id, data, record.workspace_id)
    db.flush()
    return new_version


# ---------------------------------------------------------------------------
# Upgrade processing
# ---------------------------------------------------------------------------


def _error_payload(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"code": code, "message": message, "details": details or {}, "at": utcnow().isoformat()}


async def _check_connector_health(db: Session, connector_key: str, target_version: str) -> dict[str, Any]:
    loaded = load_release_instance(db, connector_key, target_version)
    if not loaded:
        raise UpgradeFailure(
            "CONNECTOR_VERSION_UNAVAILABLE",
            f"Connector '{connector_key}' version {target_version} is not executable.",
        )
    from app.connectors import get_registry

    registry = get_registry()
    instance = registry.get_versioned(connector_key, target_version)
    if instance is None:
        raise UpgradeFailure(
            "CONNECTOR_VERSION_UNAVAILABLE",
            f"Connector '{connector_key}' version {target_version} could not be loaded.",
        )
    if not callable(getattr(instance, "op_execute", None)):
        raise UpgradeFailure(
            "CONNECTOR_HEALTH_FAILED",
            "Target connector implementation has no executable operation handler.",
        )
    health: dict[str, Any] = {"loaded": True, "implementation": type(instance).__name__}
    health_check = getattr(instance, "op_health_check", None)
    if callable(health_check):
        try:
            result = health_check()
            if inspect.isawaitable(result):
                result = await result
            model_dump = getattr(result, "model_dump", None)
            if callable(model_dump):
                result = model_dump(mode="json")
            health["health_check"] = result if isinstance(result, dict) else str(result)
        except Exception as exc:
            raise UpgradeFailure(
                "CONNECTOR_HEALTH_FAILED",
                f"Connector health check failed: {exc}",
            ) from exc
    return health


def _snapshot_workflows(
    db: Session, workflow_plans: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    snapshots: list[dict[str, Any]] = []
    for plan in workflow_plans:
        record = db.get(WorkflowRecord, plan["workflow_id"])
        if record is None:
            continue
        snapshots.append(
            {
                "workflow_id": record.id,
                "version": record.version,
                "name": record.name,
                "active": bool(record.active),
                "data": copy.deepcopy(record.data or {}),
            }
        )
    return snapshots


def _credential_snapshot(db: Session, workflow_plans: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ids: set[str] = set()
    for plan in workflow_plans:
        for impact in plan.get("node_impacts") or []:
            for cred_id in (impact.get("new_credentials") or {}).values():
                if cred_id:
                    ids.add(str(cred_id))
    rows: list[dict[str, Any]] = []
    for cred_id in sorted(ids):
        rec = db.get(Credential, cred_id)
        rows.append(
            {
                "credential_id": cred_id,
                "exists": rec is not None,
                "type": rec.type if rec is not None else None,
                "owner_scope": rec.owner_scope if rec is not None else None,
                "workspace_id": rec.workspace_id if rec is not None else None,
            }
        )
    return rows


def _persist_failure_and_recovery(
    db: Session,
    request: ConnectorUpgradeRequest,
    *,
    step_key: str | None,
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
    retryable: bool = False,
) -> str:
    """Keep the old version active and record recovery diagnostics."""
    settings = get_settings()
    now = utcnow()
    db.refresh(request)
    installation = db.get(ConnectorInstallation, request.installation_id)
    steps = _steps_for(request)
    if step_key:
        for step in steps:
            if step.get("key") == step_key:
                step["status"] = "failed"
                step["completed_at"] = now.isoformat()
                step["detail"] = {"code": code, "message": message}
    if (
        retryable
        and request.status not in (UPGRADE_STATUS_COMPLETED, UPGRADE_STATUS_ROLLED_BACK, UPGRADE_STATUS_CANCELLED)
        and int(request.attempts or 0) + 1 < int(request.max_attempts or 1)
    ):
        request.attempts = int(request.attempts or 0) + 1
        request.status = UPGRADE_STATUS_QUEUED
        request.current_step = None
        request.next_attempt_at = now + timedelta(
            seconds=max(1, int(getattr(settings, "connector_upgrade_retry_backoff_seconds", 5) or 5))
            * int(request.attempts or 1)
        )
        request.error_json = _error_payload(code, message, details)
        request.steps_json = steps
        request.updated_at = now
        if installation is not None and installation.active_version == request.from_version:
            installation.status = INSTALLATION_STATUS_UPGRADING
        db.commit()
        try:
            log_event(
                db,
                "connector.upgrade_retry_scheduled",
                target_type="connector_installation",
                target_id=request.installation_id,
                user_id=request.requested_by,
                detail={"upgrade_id": request.id, "attempt": request.attempts, "code": code},
            )
        except Exception:
            logger.exception("audit write failed for upgrade retry schedule %s", request.id)
        return "retry"

    # Terminal failure: active version stays at from_version; restore any
    # snapshot configuration (before activation nothing should be dirty, but
    # this also covers a crash between workflow write and activation).
    restored_workflows: list[str] = []
    restored_configuration = False
    irreversible: list[Any] = []
    external: list[Any] = []
    try:
        snapshot = request.snapshot_json if isinstance(request.snapshot_json, dict) else None
        if snapshot:
            for item in snapshot.get("workflows") or []:
                record = db.get(WorkflowRecord, item.get("workflow_id"))
                current = installation.active_version if installation else request.from_version
                if record is None:
                    continue
                # Only restore if the workflow data diverged from the snapshot
                # and the installation was not activated to the target version.
                if current != request.to_version and record.data != item.get("data"):
                    apply_workflow_data_change(
                        db,
                        record,
                        item.get("data") or {},
                        user_id=request.requested_by,
                        reason="upgrade_failure_recovery",
                    )
                    restored_workflows.append(record.id)
                    restored_configuration = True
            irreversible = list(snapshot.get("irreversible_actions") or [])
            external = list(snapshot.get("external_side_effects") or [])
        if installation is not None:
            installation.status = INSTALLATION_STATUS_ACTIVE
            installation.updated_at = now
        request.status = UPGRADE_STATUS_FAILED
        request.active_key = None
        request.completed_at = now
        request.steps_json = steps
        request.error_json = _error_payload(code, message, details)
        request.updated_at = now
        if installation is not None:
            db.add(
                ConnectorRollbackHistory(
                    id=f"crb_{uuid.uuid4().hex[:12]}",
                    installation_id=installation.id,
                    upgrade_request_id=request.id,
                    organization_id=request.organization_id,
                    workspace_id=request.workspace_id,
                    connector_key=request.connector_key,
                    from_version=request.from_version,
                    to_version=request.from_version,
                    reason="automatic_recovery",
                    automatic=True,
                    status="recovered",
                    restored_configuration=restored_configuration,
                    restored_workflows_json=restored_workflows,
                    irreversible_actions_json=irreversible,
                    external_side_effects_json=external,
                    diagnostics_json={"code": code, "message": message},
                    performed_by=None,
                    created_at=now,
                )
            )
        db.commit()
        try:
            log_event(
                db,
                "connector.upgrade_failed",
                target_type="connector_installation",
                target_id=request.installation_id,
                user_id=request.requested_by,
                detail={
                    "upgrade_id": request.id,
                    "connector_key": request.connector_key,
                    "from_version": request.from_version,
                    "to_version": request.to_version,
                    "code": code,
                    "message": message[:500],
                },
            )
        except Exception:
            logger.exception("audit write failed for upgrade failure %s", request.id)
        return "failed"
    except Exception:
        logger.exception("failure recovery failed for upgrade %s", request.id)
        db.rollback()
        try:
            request.status = UPGRADE_STATUS_FAILED
            request.active_key = None
            request.completed_at = now
            request.error_json = _error_payload(code, message, details)
            if installation is not None:
                installation.status = INSTALLATION_STATUS_ACTIVE
            db.commit()
        except Exception:
            db.rollback()
        return "failed"


async def run_upgrade_request(request_id: str) -> str:
    """Process one upgrade request end-to-end (queue worker entry point)."""
    from app.db import get_session

    db = get_session()
    request: ConnectorUpgradeRequest | None = None
    current_step: str | None = None
    lock_conn: Any = None
    lock_id = 0
    try:
        request = db.get(ConnectorUpgradeRequest, request_id)
        if request is None:
            logger.warning("connector upgrade request %s not found", request_id)
            return "not_found"
        if request.status in UPGRADE_TERMINAL_STATUSES:
            return request.status
        if request.status == UPGRADE_STATUS_CANCELLED:
            return UPGRADE_STATUS_CANCELLED
        # Only one worker may process an upgrade request at a time, even if a
        # duplicate recovery job was enqueued. A session advisory lock on a
        # dedicated connection is released automatically if the worker dies.
        lock_conn, lock_id, acquired = try_acquire_processing_lock(
            "connector-upgrade-process", request_id
        )
        if not acquired:
            return "already_running"
        db.expire_all()
        request = db.get(ConnectorUpgradeRequest, request_id)
        if request is None:
            return "not_found"
        if request.status in UPGRADE_TERMINAL_STATUSES:
            return request.status
        if request.status == UPGRADE_STATUS_CANCELLED:
            return UPGRADE_STATUS_CANCELLED
        installation = db.get(ConnectorInstallation, request.installation_id)
        if installation is None:
            raise UpgradeFailure("INSTALLATION_NOT_FOUND", "Connector installation no longer exists.")
        now = utcnow()
        if request.timeout_at is None:
            settings = get_settings()
            request.timeout_at = now + timedelta(
                seconds=int(getattr(settings, "connector_upgrade_timeout_seconds", 300) or 300)
            )
        if request.status == UPGRADE_STATUS_QUEUED:
            request.status = UPGRADE_STATUS_RUNNING
            request.started_at = request.started_at or now
            request.error_json = None
            if not request.steps_json:
                request.steps_json = new_steps()
            request.updated_at = now
            db.commit()
        if request.timeout_at is not None and now > request.timeout_at:
            raise UpgradeFailure("UPGRADE_TIMEOUT", "Connector upgrade exceeded its timeout.")

        # Crash recovery: activation committed before the worker died.
        if installation.active_version == request.to_version:
            steps = _steps_for(request)
            for step in steps:
                if step.get("key") in ("verify", "notify"):
                    continue
                if step.get("status") not in ("completed", "skipped"):
                    step["status"] = "completed"
                    step["completed_at"] = step.get("completed_at") or now.isoformat()
            request.steps_json = steps
            request.progress = 90
            request.updated_at = now
            db.commit()
            current_step = "verify"
            _step_running(db, request, "verify")
            verification = _verify_activated_state(db, request, installation)
            if not verification["ok"]:
                raise UpgradeFailure(
                    "POST_UPGRADE_VERIFICATION_FAILED",
                    verification["message"],
                    details=verification,
                )
            _step_complete(db, request, "verify", verification)
            current_step = "notify"
            return _complete_upgrade(db, request, installation)

        if installation.active_version != request.from_version:
            raise UpgradeFailure(
                "INSTALLATION_VERSION_CHANGED",
                "The installation version changed while the upgrade was queued.",
                details={
                    "expected_from": request.from_version,
                    "current_version": installation.active_version,
                },
            )

        # 1. initialize
        current_step = "initialize"
        _step_running(db, request, current_step)
        _step_complete(
            db,
            request,
            current_step,
            {
                "connector_key": request.connector_key,
                "from_version": request.from_version,
                "to_version": request.to_version,
            },
        )

        # 2. authorize
        current_step = "authorize"
        _step_running(db, request, current_step)
        workspace = db.get(Workspace, request.workspace_id)
        if workspace is None or workspace.organization_id != installation.organization_id:
            raise UpgradeFailure("AUTHORIZATION_FAILED", "Workspace no longer matches the installation.")
        org = db.get(Organization, installation.organization_id)
        if org is not None and not org.is_active:
            raise UpgradeFailure("AUTHORIZATION_FAILED", "Organization is suspended.")
        if request.requested_by is None:
            # System-initiated automatic propagation is authorized only while
            # the workspace/organization remain valid. There is no user actor
            # whose membership/role could be checked or spoofed.
            _step_complete(
                db,
                request,
                current_step,
                {"authorized_user": None, "authorized_system": True},
            )
        else:
            actor = db.get(User, request.requested_by)
            if actor is None or not actor.active:
                raise UpgradeFailure("AUTHORIZATION_FAILED", "Requesting user is missing or inactive.")
            if not workspace_can_edit_connector(db, workspace, actor):
                raise UpgradeFailure(
                    "AUTHORIZATION_FAILED",
                    "Requesting user no longer has permission to upgrade this workspace connector.",
                )
            _step_complete(
                db,
                request,
                current_step,
                {"authorized_user": actor.id, "authorized_system": False},
            )

        # 3. dependencies
        current_step = "dependencies"
        _step_running(db, request, current_step)
        target_release = get_release(db, request.connector_key, request.to_version)
        if target_release is None:
            raise UpgradeFailure(
                "RELEASE_NOT_FOUND",
                f"Target release {request.connector_key}@{request.to_version} no longer exists.",
            )
        if not release_integrity_ok(target_release):
            raise UpgradeFailure(
                "RELEASE_INTEGRITY_FAILED",
                "Target release failed content integrity verification.",
            )
        if target_release.status != RELEASE_STATUS_ACTIVE:
            raise UpgradeFailure(
                "RELEASE_NOT_ACTIVE",
                f"Target release is {target_release.status} and cannot be activated.",
            )
        target_definition = parse_definition(target_release.definition_json)
        current_release = get_release(db, request.connector_key, request.from_version)
        if current_release is None:
            current_release = ensure_release_for_definition(db, request.connector_key, request.from_version)
        old_definition = (
            parse_definition(current_release.definition_json)
            if current_release is not None
            else None
        )
        if compare_versions(request.to_version, request.from_version) <= 0:
            raise UpgradeFailure("INVALID_VERSION_ORDER", "Target version must be newer than the current version.")
        _step_complete(
            db,
            request,
            current_step,
            {
                "target_status": target_release.status,
                "content_sha256": target_release.content_sha256,
                "migration_count": len(target_release.migrations_json or []),
            },
        )

        # 4. workflow impact
        current_step = "workflow_impact"
        _step_running(db, request, current_step)
        preview = preview_upgrade(
            db,
            installation,
            target_version=request.to_version,
            migrate_workflows=bool(request.migrate_workflows),
            workflow_ids=(
                list(request.workflow_ids_json)
                if request.workflow_ids_json is not None
                else None
            ),
            actor_user_id=request.requested_by,
        )
        if request.migrate_workflows and not preview["migratable"]:
            raise UpgradeFailure(
                "WORKFLOW_INCOMPATIBLE",
                "One or more workflows cannot be migrated safely to the target connector version.",
                details={
                    "blocked_workflow_count": preview["workflow_blocked_count"],
                    "credential_blocking": preview["credential_blocking"],
                    "workflow_impacts": preview["workflow_impacts"],
                },
            )
        if preview["requires_acknowledgement"] and not request.acknowledge_breaking_changes:
            raise UpgradeFailure(
                "BREAKING_CHANGE_NOT_ACKNOWLEDGED",
                "Breaking changes require explicit acknowledgement before activation.",
                details={
                    "declared_breaking_changes": preview["declared_breaking_changes"],
                    "detected_breaking_changes": preview["detected_breaking_changes"],
                },
            )
        request.impact_json = preview
        db.commit()
        _step_complete(db, request, current_step, {"summary": preview["summary"]})

        # 5. configuration compatibility
        current_step = "configuration"
        _step_running(db, request, current_step)
        plans = preview["workflow_plans"]
        selected_ids = (
            {str(wid) for wid in request.workflow_ids_json}
            if request.workflow_ids_json is not None
            else None
        )
        selected_plans = [
            plan for plan in plans
            if selected_ids is None or plan["workflow_id"] in selected_ids
        ]
        if request.migrate_workflows and any(plan["status"] == "blocked" for plan in selected_plans):
            raise UpgradeFailure(
                "CONFIG_INCOMPATIBLE",
                "Incompatible workflow configuration detected during migration planning.",
            )
        staged_workflows: list[dict[str, Any]] = []
        if request.migrate_workflows:
            for plan in selected_plans:
                if plan["status"] == "blocked" or plan.get("new_data") is None:
                    continue
                staged_workflows.append(
                    {
                        "workflow_id": plan["workflow_id"],
                        "base_version": plan["base_version"],
                        "new_data": plan["new_data"],
                        "changes": [
                            {
                                "node_id": impact["node_id"],
                                "from_version": impact["from_version"],
                                "to_version": impact["to_version"],
                                "operation": impact["operation"],
                                "migrations_applied": impact["migrations_applied"],
                            }
                            for impact in plan["node_impacts"]
                        ],
                    }
                )
        request.staged_json = {"workflows": staged_workflows}
        db.commit()
        _step_complete(
            db,
            request,
            current_step,
            {
                "staged_workflow_count": len(staged_workflows),
                "migrate_workflows": bool(request.migrate_workflows),
            },
        )

        # 6. credentials
        current_step = "credentials"
        _step_running(db, request, current_step)
        if request.migrate_workflows and preview["credential_blocking"]:
            raise UpgradeFailure(
                "CREDENTIAL_VALIDATION_FAILED",
                "One or more workflow credentials failed validation for the target version.",
                details={"credential_checks": preview["credential_checks"]},
            )
        credential_checks, _ = _collect_credentials(db, selected_plans, target_definition)
        _step_complete(
            db,
            request,
            current_step,
            {
                "checked": len(credential_checks),
                "failed": sum(1 for item in credential_checks if item.get("status") != "ok"),
            },
        )

        # 7. snapshot
        current_step = "snapshot"
        _step_running(db, request, current_step)
        workflow_snapshots = (
            _snapshot_workflows(db, selected_plans) if request.migrate_workflows else []
        )
        snapshot = {
            "captured_at": utcnow().isoformat(),
            "installation": {
                "id": installation.id,
                "connector_key": installation.connector_key,
                "active_version": installation.active_version,
                "previous_version": installation.previous_version,
                "status": installation.status,
            },
            "from_version": request.from_version,
            "to_version": request.to_version,
            "workflows": workflow_snapshots,
            "credentials": _credential_snapshot(db, selected_plans),
            "irreversible_actions": preview["irreversible_actions"],
            "external_side_effects": preview["external_side_effects"],
            "target_release_sha256": target_release.content_sha256,
        }
        request.snapshot_json = snapshot
        request.snapshot_summary_json = {
            "workflow_count": len(workflow_snapshots),
            "credential_count": len(snapshot["credentials"]),
            "irreversible_count": len(preview["irreversible_actions"]),
            "external_side_effect_count": len(preview["external_side_effects"]),
        }
        db.commit()
        _step_complete(db, request, current_step, request.snapshot_summary_json)

        # 8. migrate
        current_step = "migrate"
        _step_running(db, request, current_step)
        applied_migrations: list[dict[str, Any]] = []
        seen_migrations: set[str] = set()
        for plan in selected_plans:
            for impact in plan["node_impacts"]:
                for descriptor in impact.get("applied_descriptors") or []:
                    mid = str(descriptor.get("id") or "migration")
                    if mid not in seen_migrations:
                        seen_migrations.add(mid)
                        applied_migrations.append(descriptor)
        if request.migrate_workflows:
            # Allow registered custom handlers to adjust staged workflow data.
            staged_snapshot: dict[str, Any] = {}
            staged_value: Any = request.staged_json
            if isinstance(staged_value, dict):
                staged_snapshot = staged_value
            handler = run_registered_handler(
                request.connector_key,
                request.from_version,
                request.to_version,
                {
                    "db": db,
                    "request": request,
                    "installation": installation,
                    "workflows": staged_snapshot.get("workflows", []),
                },
            )
            if handler:
                staged_workflows = handler.get("workflows", staged_workflows)
                request.staged_json = {**(request.staged_json or {}), "workflows": staged_workflows}
                if handler.get("migrations"):
                    applied_migrations.extend(handler["migrations"])
                if handler.get("irreversible_actions"):
                    preview["irreversible_actions"].extend(handler["irreversible_actions"])
                if handler.get("external_side_effects"):
                    preview["external_side_effects"].extend(handler["external_side_effects"])
        staged_migrations = sorted(
            {
                str(descriptor.get("id"))
                for descriptor in applied_migrations
                if descriptor.get("id")
            }
        )
        request.staged_json = {
            **(request.staged_json or {"workflows": staged_workflows}),
            "migrations": applied_migrations,
            "irreversible_actions": preview["irreversible_actions"],
            "external_side_effects": preview["external_side_effects"],
        }
        request.updated_at = utcnow()
        db.commit()
        _step_complete(
            db,
            request,
            current_step,
            {
                "staged_workflow_count": len(staged_workflows),
                "applied_migrations": staged_migrations,
                "irreversible_actions": preview["irreversible_actions"],
                "external_side_effects": preview["external_side_effects"],
            },
        )

        # 9. health / functionality
        current_step = "health"
        _step_running(db, request, current_step)
        health = await _check_connector_health(db, request.connector_key, request.to_version)
        for staged in staged_workflows or []:
            try:
                _validate_staged_workflow(staged["new_data"])
            except Exception as exc:
                raise UpgradeFailure(
                    "STAGED_WORKFLOW_INVALID",
                    f"Staged workflow validation failed: {exc}",
                ) from exc
            workflow = Workflow.model_validate(staged["new_data"])
            for node in workflow.nodes:
                if type_map_connector(node.type) != request.connector_key:
                    continue
                operation = (node.parameters or {}).get("operation")
                if operation and str(operation) not in (target_definition.operations or {}):
                    raise UpgradeFailure(
                        "STAGED_OPERATION_MISSING",
                        f"Operation '{operation}' does not exist in target connector version.",
                    )
        _step_complete(db, request, current_step, health)

        # 10. atomic activation
        current_step = "activate"
        _step_running(db, request, current_step)
        now = utcnow()
        advisory_xact_lock(db, "connector-installation", installation.id)
        db.refresh(request)
        locked_installation = db.scalar(
            select(ConnectorInstallation)
            .where(ConnectorInstallation.id == installation.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked_installation is None:
            raise UpgradeFailure("INSTALLATION_NOT_FOUND", "Connector installation no longer exists.")
        if locked_installation.active_version != request.from_version:
            raise UpgradeFailure(
                "INSTALLATION_VERSION_CHANGED",
                "The installation version changed before activation.",
                details={
                    "expected_from": request.from_version,
                    "current_version": locked_installation.active_version,
                },
            )
        if request.status != UPGRADE_STATUS_RUNNING:
            raise UpgradeFailure("UPGRADE_STATE_CHANGED", "Upgrade request is no longer running.")
        activated_workflow_ids: list[str] = []
        try:
            if request.migrate_workflows:
                staged_map = {
                    item["workflow_id"]: item for item in staged_workflows
                }
                for workflow_id, staged in staged_map.items():
                    record = db.scalar(
                        select(WorkflowRecord)
                        .where(WorkflowRecord.id == workflow_id)
                        .with_for_update()
                        .execution_options(populate_existing=True)
                    )
                    if (
                        record is None
                        or record.deleted_at is not None
                        or (
                            record.workspace_id is not None
                            and record.workspace_id != locked_installation.workspace_id
                        )
                    ):
                        raise UpgradeFailure(
                            "WORKFLOW_CHANGED_DURING_UPGRADE",
                            f"Workflow '{workflow_id}' changed or was removed during the upgrade.",
                        )
                    if int(record.version or 0) != int(staged.get("base_version") or 0):
                        raise UpgradeFailure(
                            "WORKFLOW_CHANGED_DURING_UPGRADE",
                            f"Workflow '{workflow_id}' was modified after the upgrade was planned. Review and retry.",
                        )
                    apply_workflow_data_change(
                        db,
                        record,
                        staged["new_data"],
                        user_id=request.requested_by,
                        reason="connector_upgrade",
                    )
                    activated_workflow_ids.append(workflow_id)
            locked_installation.active_version = request.to_version
            locked_installation.previous_version = request.from_version
            locked_installation.status = INSTALLATION_STATUS_ACTIVE
            locked_installation.last_upgraded_at = now
            locked_installation.updated_at = now
            db.add(
                ConnectorMigrationHistory(
                    id=f"cmh_{uuid.uuid4().hex[:12]}",
                    upgrade_request_id=request.id,
                    installation_id=locked_installation.id,
                    organization_id=locked_installation.organization_id,
                    workspace_id=locked_installation.workspace_id,
                    connector_key=locked_installation.connector_key,
                    from_version=request.from_version,
                    to_version=request.to_version,
                    direction="upgrade",
                    status="completed",
                    migrations_json=applied_migrations,
                    summary=(
                        f"Upgraded {locked_installation.connector_key} from "
                        f"{request.from_version} to {request.to_version}."
                    ),
                    details_json={
                        "workflow_ids": activated_workflow_ids,
                        "migrate_workflows": bool(request.migrate_workflows),
                        "target_release_sha256": target_release.content_sha256,
                    },
                    irreversible_actions_json=preview["irreversible_actions"],
                    external_side_effects_json=preview["external_side_effects"],
                    performed_by=request.requested_by,
                    created_at=now,
                )
            )
            request.progress = 85
            request.updated_at = now
            db.commit()
        except UpgradeFailure:
            db.rollback()
            raise
        except Exception as exc:
            db.rollback()
            raise UpgradeFailure(
                "ACTIVATION_FAILED",
                f"Atomic activation failed: {exc}",
                retryable=True,
            ) from exc
        _step_complete(db, request, current_step, {"workflow_ids": activated_workflow_ids})

        # 11. post-upgrade verification
        current_step = "verify"
        _step_running(db, request, current_step)
        verification = _verify_activated_state(db, request, locked_installation)
        if not verification["ok"]:
            # Automatic rollback to the previous version + workflow snapshot.
            _step_complete(
                db,
                request,
                "verify",
                verification,
                status="failed",
            )
            rollback_installation(
                db,
                locked_installation,
                target_version=request.from_version,
                reason="post_upgrade_verification_failed",
                automatic=True,
                upgrade_request=request,
                actor_id=None,
                restore_snapshot=True,
                allow_while_running=True,
            )
            _step_complete(db, request, "notify", {"status": "rolled_back", "automatic": True}, status="failed")
            request.status = UPGRADE_STATUS_ROLLED_BACK
            request.active_key = None
            request.completed_at = utcnow()
            request.error_json = _error_payload(
                "POST_UPGRADE_VERIFICATION_FAILED",
                verification["message"],
                verification,
            )
            db.commit()
            try:
                log_event(
                    db,
                    "connector.upgrade_rolled_back",
                    target_type="connector_installation",
                    target_id=request.installation_id,
                    user_id=request.requested_by,
                    detail={"upgrade_id": request.id, "code": "POST_UPGRADE_VERIFICATION_FAILED"},
                )
            except Exception:
                logger.exception("audit write failed for automatic rollback %s", request.id)
            return "rolled_back"
        _step_complete(db, request, current_step, verification)

        # 12. notify / complete
        current_step = "notify"
        _step_running(db, request, current_step)
        return _complete_upgrade(db, request, locked_installation)
    except UpgradeFailure as exc:
        if request is not None:
            return _persist_failure_and_recovery(
                db,
                request,
                step_key=current_step,
                code=exc.code,
                message=exc.message,
                details=exc.details,
                retryable=exc.retryable,
            )
        logger.error("connector upgrade failed before loading request: %s", exc)
        return "failed"
    except Exception as exc:
        logger.exception("unexpected connector upgrade failure for %s", request_id)
        if request is not None:
            from app.services.connector_errors import ConnectorLifecycleError

            if isinstance(exc, ConnectorLifecycleError):
                return _persist_failure_and_recovery(
                    db,
                    request,
                    step_key=current_step,
                    code=exc.code,
                    message=exc.message,
                    details=exc.detail,
                    retryable=False,
                )
            retryable = exc.__class__.__name__ in ("OperationalError", "TimeoutError", "InterfaceError")
            return _persist_failure_and_recovery(
                db,
                request,
                step_key=current_step,
                code="UPGRADE_INTERNAL_ERROR",
                message=str(exc)[:500],
                details={"exception": type(exc).__name__},
                retryable=retryable,
            )
        return "failed"
    finally:
        db.close()
        release_processing_lock(lock_conn, lock_id)


def type_map_connector(node_type: str) -> str | None:
    return node_type_map().get(node_type)


def _verify_activated_state(
    db: Session,
    request: ConnectorUpgradeRequest,
    installation: ConnectorInstallation,
) -> dict[str, Any]:
    db.refresh(installation)
    if installation.active_version != request.to_version:
        return {
            "ok": False,
            "message": (
                f"Installation active version is {installation.active_version}, "
                f"expected {request.to_version}."
            ),
        }
    release = get_release(db, request.connector_key, request.to_version)
    if release is None or not release_integrity_ok(release):
        return {"ok": False, "message": "Activated release is missing or failed integrity verification."}
    if not load_release_instance(db, request.connector_key, request.to_version):
        return {"ok": False, "message": "Activated connector implementation is not loadable."}
    staged = request.staged_json if isinstance(request.staged_json, dict) else {}
    workflow_ids = [
        str(item.get("workflow_id"))
        for item in staged.get("workflows") or []
        if isinstance(item, dict) and item.get("workflow_id")
    ]
    for workflow_id in workflow_ids:
        record = db.get(WorkflowRecord, workflow_id)
        if record is None or record.deleted_at is not None:
            continue
        try:
            workflow = Workflow.model_validate(record.data)
            validate_graph(workflow, validate_params=False)
            topological_sort(build_graph(workflow))
        except Exception as exc:
            return {
                "ok": False,
                "message": f"Workflow '{workflow_id}' failed validation after activation: {exc}",
            }
        connector_types = node_type_map()
        for node in workflow.nodes:
            key = connector_types.get(node.type) or connector_key_for_node_type(
                node.type, str(getattr(node, "connector_version", "") or "") or None
            )
            if key != request.connector_key:
                continue
            pinned = str(getattr(node, "connector_version", "") or "")
            if pinned and pinned != request.to_version:
                return {
                    "ok": False,
                    "message": (
                        f"Workflow '{workflow_id}' node '{node.id}' is still pinned to "
                        f"{pinned} after migration to {request.to_version}."
                    ),
                }
    return {
        "ok": True,
        "active_version": installation.active_version,
        "verified_workflows": workflow_ids,
    }


def _complete_upgrade(
    db: Session,
    request: ConnectorUpgradeRequest,
    installation: ConnectorInstallation,
) -> str:
    now = utcnow()
    steps = _steps_for(request)
    for step in steps:
        if step.get("status") not in ("completed", "failed", "skipped"):
            step["status"] = "completed"
            step["completed_at"] = step.get("completed_at") or now.isoformat()
    for step in steps:
        if step.get("key") == "notify" and step.get("status") == "pending":
            step["status"] = "completed"
            step["completed_at"] = now.isoformat()
    request.steps_json = steps
    request.status = UPGRADE_STATUS_COMPLETED
    request.current_step = "notify"
    request.progress = 100
    request.active_key = None
    request.completed_at = now
    request.updated_at = now
    request.error_json = None
    installation.status = INSTALLATION_STATUS_ACTIVE
    installation.updated_at = now
    if request.requested_by is None:
        # Automatic/system upgrades move the shared installation for every
        # workspace member. Advance stale per-user defaults/deferrals only
        # after a successful activation so failed upgrades never hide the
        # pending update indicator.
        preferences = list(
            db.scalars(
                select(ConnectorUserPreference).where(
                    ConnectorUserPreference.workspace_id == installation.workspace_id,
                    ConnectorUserPreference.connector_key == installation.connector_key,
                )
            ).all()
        )
        for preference in preferences:
            changed = False
            if (
                preference.preferred_version
                and is_valid_semver(preference.preferred_version)
                and compare_versions(preference.preferred_version, request.to_version) < 0
            ):
                preference.preferred_version = request.to_version
                changed = True
            deferred = preference.deferred_target_version
            if (
                deferred
                and is_valid_semver(deferred)
                and compare_versions(request.to_version, deferred) >= 0
            ):
                preference.deferred_target_version = None
                preference.deferred_note = None
                changed = True
            if changed:
                preference.updated_at = now
    db.commit()
    try:
        log_event(
            db,
            "connector.upgrade_completed",
            target_type="connector_installation",
            target_id=request.installation_id,
            user_id=request.requested_by,
            detail={
                "upgrade_id": request.id,
                "connector_key": request.connector_key,
                "from_version": request.from_version,
                "to_version": request.to_version,
                "workflow_ids": (
                    request.staged_json or {}
                ).get("workflows") and [
                    item.get("workflow_id") for item in (request.staged_json or {}).get("workflows") or []
                ],
            },
        )
    except Exception:
        logger.exception("audit write failed for connector upgrade completion %s", request.id)
    # A newer safe release may have been published while this upgrade was
    # queued/running, in which case its propagation skipped this installation
    # because an upgrade was already active. Re-evaluate now that the request
    # is complete so automatic updates are never stranded behind a previous
    # upgrade. Same-version retries are prevented by the deterministic
    # idempotency key, and unsafe releases are skipped by propagate_release.
    try:
        from app.services.connector_auto_updates import propagate_release

        propagate_release(
            db,
            request.connector_key,
            None,
            triggered_by=request.requested_by,
        )
    except Exception:
        logger.exception(
            "post-upgrade auto-update propagation failed for %s", request.connector_key
        )
        db.rollback()
    return "success"


# ---------------------------------------------------------------------------
# Manual rollback
# ---------------------------------------------------------------------------


def rollback_installation(
    db: Session,
    installation: ConnectorInstallation,
    *,
    target_version: str | None = None,
    reason: str = "manual",
    automatic: bool = False,
    upgrade_request: ConnectorUpgradeRequest | None = None,
    actor_id: int | None = None,
    restore_snapshot: bool = True,
    allow_while_running: bool = False,
) -> ConnectorRollbackHistory:
    advisory_xact_lock(db, "connector-installation", installation.id)
    db.refresh(installation)
    if not allow_while_running:
        active = db.scalar(
            select(ConnectorUpgradeRequest).where(
                ConnectorUpgradeRequest.installation_id == installation.id,
                ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
            )
        )
        if active is not None:
            raise ConnectorUpgradeInProgressError(
                "Wait for the active connector upgrade to finish before rolling back.",
                detail={"upgrade_id": active.id},
            )
    current_version = installation.active_version
    chosen = target_version or installation.previous_version
    if not chosen:
        raise ConnectorValidationError("No previous version is available for rollback.")
    try:
        chosen = require_version(chosen)
    except ValueError as exc:
        raise ConnectorValidationError(str(exc)) from exc
    if chosen == current_version:
        raise ConnectorValidationError("Rollback target is already the installed version.")
    target_release = get_release(db, installation.connector_key, chosen)
    if target_release is None:
        raise ConnectorReleaseNotFoundError(
            f"Connector release {installation.connector_key}@{chosen} was not found."
        )
    if target_release.status == "yanked":
        raise ConnectorValidationError("Yanked releases cannot be selected as a rollback target.")
    if not release_integrity_ok(target_release):
        raise ConnectorValidationError("Rollback target failed release integrity verification.")
    try:
        parse_definition(target_release.definition_json)
    except Exception as exc:
        raise ConnectorValidationError(f"Rollback target definition is invalid: {exc}") from exc

    snapshot = None
    source_request = upgrade_request
    if restore_snapshot:
        if source_request is not None and isinstance(source_request.snapshot_json, dict):
            snapshot = source_request.snapshot_json
        else:
            candidates = list(
                db.scalars(
                    select(ConnectorUpgradeRequest)
                    .where(
                        ConnectorUpgradeRequest.installation_id == installation.id,
                        ConnectorUpgradeRequest.to_version == current_version,
                        ConnectorUpgradeRequest.from_version == chosen,
                    )
                    .order_by(ConnectorUpgradeRequest.created_at.desc())
                ).all()
            )
            for candidate in candidates:
                if isinstance(candidate.snapshot_json, dict) and candidate.snapshot_json.get("workflows"):
                    snapshot = candidate.snapshot_json
                    source_request = candidate
                    break

    restored_workflows: list[str] = []
    restored_configuration = False
    now = utcnow()
    try:
        if snapshot and restore_snapshot:
            for item in snapshot.get("workflows") or []:
                workflow_id = item.get("workflow_id")
                record = db.get(WorkflowRecord, workflow_id)
                if record is None or record.deleted_at is not None:
                    continue
                if record.workspace_id is not None and record.workspace_id != installation.workspace_id:
                    continue
                if record.data != item.get("data"):
                    apply_workflow_data_change(
                        db,
                        record,
                        item.get("data") or {},
                        user_id=actor_id or installation.installed_by,
                        reason=f"connector_{reason}",
                    )
                    restored_workflows.append(record.id)
                    restored_configuration = True
        installation.previous_version = current_version
        installation.active_version = chosen
        installation.status = INSTALLATION_STATUS_ACTIVE
        installation.last_upgraded_at = now
        installation.updated_at = now
        history = ConnectorRollbackHistory(
            id=f"crb_{uuid.uuid4().hex[:12]}",
            installation_id=installation.id,
            upgrade_request_id=source_request.id if source_request is not None else None,
            organization_id=installation.organization_id,
            workspace_id=installation.workspace_id,
            connector_key=installation.connector_key,
            from_version=current_version,
            to_version=chosen,
            reason=reason[:32],
            automatic=automatic,
            status="completed",
            restored_configuration=restored_configuration,
            restored_workflows_json=restored_workflows,
            irreversible_actions_json=list((snapshot or {}).get("irreversible_actions") or []),
            external_side_effects_json=list((snapshot or {}).get("external_side_effects") or []),
            diagnostics_json={
                "restore_snapshot": restore_snapshot,
                "source_upgrade_request_id": source_request.id if source_request is not None else None,
                "note": (
                    "Irreversible migrations and external side effects recorded in the "
                    "snapshot are not undone by a version rollback."
                    if (snapshot or {}).get("irreversible_actions")
                    or (snapshot or {}).get("external_side_effects")
                    else None
                ),
            },
            performed_by=actor_id,
            created_at=now,
        )
        db.add(history)
        if source_request is not None and not automatic:
            source_request.active_key = None
        db.commit()
        db.refresh(history)
    except Exception:
        db.rollback()
        raise
    try:
        log_event(
            db,
            "connector.rollback_completed",
            target_type="connector_installation",
            target_id=installation.id,
            user_id=actor_id,
            detail={
                "rollback_id": history.id,
                "connector_key": installation.connector_key,
                "from_version": current_version,
                "to_version": chosen,
                "reason": reason,
                "automatic": automatic,
                "restored_workflows": restored_workflows,
                "restored_configuration": restored_configuration,
            },
        )
    except Exception:
        logger.exception("audit write failed for connector rollback %s", history.id)
    return history


# ---------------------------------------------------------------------------
# Serialization / history / reconciler
# ---------------------------------------------------------------------------


def upgrade_to_dict(
    db: Session,
    request: ConnectorUpgradeRequest,
    *,
    include_snapshot: bool = False,
) -> dict[str, Any]:
    installation = db.get(ConnectorInstallation, request.installation_id)
    steps = _steps_for(request)
    payload: dict[str, Any] = {
        "id": request.id,
        "installation_id": request.installation_id,
        "organization_id": request.organization_id,
        "workspace_id": request.workspace_id,
        "connector_key": request.connector_key,
        "from_version": request.from_version,
        "to_version": request.to_version,
        "status": request.status,
        "current_step": request.current_step,
        "progress": request.progress,
        "steps": steps,
        "error": request.error_json,
        "diagnostics": request.diagnostics_json,
        "migrate_workflows": bool(request.migrate_workflows),
        "workflow_ids": list(request.workflow_ids_json or []),
        "acknowledge_breaking_changes": bool(request.acknowledge_breaking_changes),
        "attempts": request.attempts,
        "max_attempts": request.max_attempts,
        "timeout_at": request.timeout_at.isoformat() if request.timeout_at else None,
        "next_attempt_at": request.next_attempt_at.isoformat() if request.next_attempt_at else None,
        "queued_at": request.queued_at.isoformat() if request.queued_at else None,
        "started_at": request.started_at.isoformat() if request.started_at else None,
        "completed_at": request.completed_at.isoformat() if request.completed_at else None,
        "created_at": request.created_at.isoformat() if request.created_at else None,
        "updated_at": request.updated_at.isoformat() if request.updated_at else None,
        "requested_by": request.requested_by,
        "snapshot_summary": request.snapshot_summary_json,
        "impact": (
            public_preview(request.impact_json)
            if isinstance(request.impact_json, dict)
            else None
        ),
        "active": request.status in UPGRADE_ACTIVE_STATUSES,
        "can_retry": request.status in (UPGRADE_STATUS_FAILED, UPGRADE_STATUS_ROLLED_BACK),
        "can_cancel": request.status == UPGRADE_STATUS_QUEUED,
        "can_rollback": bool(
            installation is not None
            and installation.active_version == request.to_version
            and request.status in (UPGRADE_STATUS_COMPLETED, UPGRADE_STATUS_ROLLED_BACK)
        ),
    }
    if include_snapshot and request.snapshot_summary_json:
        payload["snapshot_summary"] = request.snapshot_summary_json
    return payload


def list_upgrade_requests(
    db: Session, installation_id: str, *, limit: int = 50
) -> list[ConnectorUpgradeRequest]:
    return list(
        db.scalars(
            select(ConnectorUpgradeRequest)
            .where(ConnectorUpgradeRequest.installation_id == installation_id)
            .order_by(ConnectorUpgradeRequest.created_at.desc())
            .limit(limit)
        ).all()
    )


def list_migration_history(db: Session, installation_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ConnectorMigrationHistory)
        .where(ConnectorMigrationHistory.installation_id == installation_id)
        .order_by(ConnectorMigrationHistory.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "upgrade_request_id": row.upgrade_request_id,
            "connector_key": row.connector_key,
            "from_version": row.from_version,
            "to_version": row.to_version,
            "direction": row.direction,
            "status": row.status,
            "migrations": list(row.migrations_json or []),
            "summary": row.summary,
            "details": row.details_json,
            "irreversible_actions": list(row.irreversible_actions_json or []),
            "external_side_effects": list(row.external_side_effects_json or []),
            "performed_by": row.performed_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def list_rollback_history(db: Session, installation_id: str, *, limit: int = 50) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(ConnectorRollbackHistory)
        .where(ConnectorRollbackHistory.installation_id == installation_id)
        .order_by(ConnectorRollbackHistory.created_at.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": row.id,
            "upgrade_request_id": row.upgrade_request_id,
            "connector_key": row.connector_key,
            "from_version": row.from_version,
            "to_version": row.to_version,
            "reason": row.reason,
            "automatic": bool(row.automatic),
            "status": row.status,
            "restored_configuration": bool(row.restored_configuration),
            "restored_workflows": list(row.restored_workflows_json or []),
            "irreversible_actions": list(row.irreversible_actions_json or []),
            "external_side_effects": list(row.external_side_effects_json or []),
            "diagnostics": row.diagnostics_json,
            "performed_by": row.performed_by,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]


def enqueue_due_upgrades(db: Session, *, now: datetime | None = None) -> int:
    """Enqueue queued requests whose retry backoff has elapsed."""
    current = now or utcnow()
    rows = list(
        db.scalars(
            select(ConnectorUpgradeRequest).where(
                ConnectorUpgradeRequest.status == UPGRADE_STATUS_QUEUED,
                (
                    ConnectorUpgradeRequest.next_attempt_at.is_(None)
                    | (ConnectorUpgradeRequest.next_attempt_at <= current)
                ),
            )
        ).all()
    )
    enqueued = 0
    for request in rows:
        if enqueue_upgrade_job(request):
            enqueued += 1
    return enqueued


def recover_stale_upgrades(db: Session, *, now: datetime | None = None) -> int:
    """Requeue or fail requests whose worker lease/processing became stale."""
    settings = get_settings()
    current = now or utcnow()
    stale_cutoff = current - timedelta(
        seconds=int(getattr(settings, "connector_upgrade_stale_seconds", 120) or 120)
    )
    rows = list(
        db.scalars(
            select(ConnectorUpgradeRequest).where(
                ConnectorUpgradeRequest.status == UPGRADE_STATUS_RUNNING
            )
        ).all()
    )
    recovered = 0
    for request in rows:
        if request.timeout_at is not None and request.timeout_at <= current:
            result = _persist_failure_and_recovery(
                db,
                request,
                step_key=request.current_step,
                code="UPGRADE_TIMEOUT",
                message="Connector upgrade exceeded its timeout.",
                retryable=False,
            )
            if result == "failed":
                recovered += 1
            continue
        updated_at = request.updated_at
        if updated_at is not None and updated_at.tzinfo is None:
            updated_at = updated_at.replace(tzinfo=UTC)
        if updated_at is not None and updated_at < stale_cutoff:
            result = _persist_failure_and_recovery(
                db,
                request,
                step_key=request.current_step,
                code="WORKER_LEASE_LOST",
                message="Upgrade worker lease expired before the request completed.",
                retryable=True,
            )
            if result in ("retry", "failed"):
                recovered += 1
    return recovered


def reconcile_connector_upgrades() -> dict[str, int]:
    from app.db import get_session

    db = get_session()
    try:
        stale = recover_stale_upgrades(db)
        due = enqueue_due_upgrades(db)
        return {"stale_recovered": stale, "enqueued": due}
    except Exception:
        db.rollback()
        logger.exception("connector upgrade reconciliation failed")
        return {"stale_recovered": 0, "enqueued": 0}
    finally:
        db.close()
