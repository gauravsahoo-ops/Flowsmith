"""Bulk connector update planning, queueing and progress reporting.

A bulk update is represented as one ordinary :class:`ConnectorUpgradeRequest`
per eligible installation. The requests are tagged with a shared idempotency
key prefix (``bulk:<batch_id>:``) so progress, retries, audit history and the
existing worker state machine are reused without a separate job/state table.
"""

from __future__ import annotations

import logging
import uuid
from collections import Counter, defaultdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session, defer

from app.connectors.versioning.semver import compare_versions, is_valid_semver
from app.models import (
    ConnectorInstallation,
    ConnectorRelease,
    ConnectorUpgradeRequest,
    ConnectorUserPreference,
    Workspace,
)
from app.models.connector_lifecycle import (
    UPGRADE_ACTIVE_STATUSES,
    UPGRADE_STATUS_CANCELLED,
    UPGRADE_STATUS_COMPLETED,
    UPGRADE_STATUS_FAILED,
    UPGRADE_STATUS_ROLLED_BACK,
    UPGRADE_TERMINAL_STATUSES,
)
from app.services.connector_errors import (
    ConnectorBreakingChangeError,
    ConnectorLifecycleError,
    ConnectorUpgradeInProgressError,
    ConnectorUpgradeNotFoundError,
    ConnectorValidationError,
)
from app.services.connector_installations import (
    accessible_workspaces_for_user,
    resolve_workspace,
    utcnow,
    workspace_editability_map,
)
from app.services.connector_releases import list_releases, release_to_dict
from app.services.connector_upgrades import (
    create_upgrade_request,
    preview_upgrade,
)

logger = logging.getLogger("connector_bulk_updates")

_BATCH_PREFIX = "bulk:"


def _version_sort_key(version: str) -> tuple[int, int, int]:
    try:
        parts = tuple(int(part) for part in str(version).split("."))
        if len(parts) == 3:
            return parts  # type: ignore[return-value]
    except (TypeError, ValueError):
        pass
    return (0, 0, 0)


def _batch_key(batch_id: str, installation_id: str) -> str:
    return f"{_BATCH_PREFIX}{batch_id}:{installation_id}"


def _batch_like(batch_id: str) -> str:
    return f"{_BATCH_PREFIX}{batch_id}:%"


def _latest_active_releases(db: Session) -> dict[str, ConnectorRelease]:
    rows = db.scalars(
        select(ConnectorRelease)
        .options(
            defer(ConnectorRelease.definition_json),
            defer(ConnectorRelease.source_json),
        )
        .where(ConnectorRelease.status == "active")
    ).all()
    latest: dict[str, ConnectorRelease] = {}
    for row in rows:
        current = latest.get(row.connector_key)
        if current is None or compare_versions(row.version, current.version) > 0:
            latest[row.connector_key] = row
    return latest


def _pending_installations(
    db: Session,
    user: Any,
    *,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    if workspace_id:
        workspace = resolve_workspace(db, user, workspace_id)
        workspaces = [workspace]
    else:
        workspaces = accessible_workspaces_for_user(db, user)
    workspace_by_id = {ws.id: ws for ws in workspaces}
    if not workspaces:
        return {
            "workspaces": workspaces,
            "workspace_by_id": workspace_by_id,
            "pending": [],
            "skipped_view_only": 0,
            "skipped_active": 0,
        }
    editability = workspace_editability_map(db, workspaces, user)
    latest = _latest_active_releases(db)
    workspace_ids = [ws.id for ws in workspaces]
    installations = list(
        db.scalars(
            select(ConnectorInstallation)
            .where(ConnectorInstallation.workspace_id.in_(workspace_ids))
            .order_by(
                ConnectorInstallation.connector_key,
                ConnectorInstallation.workspace_id,
            )
        ).all()
    )
    installation_ids = [row.id for row in installations]
    active_installation_ids: set[str] = set()
    if installation_ids:
        active_installation_ids = set(
            db.scalars(
                select(ConnectorUpgradeRequest.installation_id).where(
                    ConnectorUpgradeRequest.installation_id.in_(installation_ids),
                    ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
                )
            ).all()
        )
    pending: list[tuple[ConnectorInstallation, ConnectorRelease]] = []
    skipped_view_only = 0
    skipped_active = 0
    for installation in installations:
        target = latest.get(installation.connector_key)
        if target is None or compare_versions(target.version, installation.active_version) <= 0:
            continue
        if not editability.get(installation.workspace_id, False):
            skipped_view_only += 1
            continue
        if installation.id in active_installation_ids:
            skipped_active += 1
            continue
        pending.append((installation, target))
    return {
        "workspaces": workspaces,
        "workspace_by_id": workspace_by_id,
        "pending": pending,
        "skipped_view_only": skipped_view_only,
        "skipped_active": skipped_active,
    }


def _release_notes_between(
    db: Session,
    connector_key: str,
    *,
    from_versions: list[str],
    target_version: str,
) -> list[dict[str, Any]]:
    if not from_versions:
        return []
    lowest = from_versions[0]
    for version in from_versions[1:]:
        if compare_versions(version, lowest) < 0:
            lowest = version
    notes: list[dict[str, Any]] = []
    for row in list_releases(db, connector_key, include_all=False):
        if compare_versions(row.version, target_version) > 0:
            continue
        if compare_versions(row.version, lowest) <= 0:
            continue
        notes.append(release_to_dict(row))
    notes.reverse()
    return notes


def _connector_display_name(connector_key: str) -> str:
    try:
        from app.connectors import ensure_builtin_connectors, get_registry

        ensure_builtin_connectors()
        definition = get_registry().get_definition(connector_key)
        if definition is not None and definition.display_name:
            return definition.display_name
    except Exception:
        pass
    return connector_key.replace("_", " ").title()


def build_bulk_preview(
    db: Session,
    user: Any,
    *,
    workspace_id: str | None = None,
    migrate_workflows: bool = True,
) -> dict[str, Any]:
    plan = _pending_installations(db, user, workspace_id=workspace_id)
    workspaces = plan["workspaces"]
    workspace_by_id = plan["workspace_by_id"]
    pending = plan["pending"]
    scope = "workspace" if workspace_id else "all"
    scope_workspace = workspace_by_id.get(str(workspace_id)) if workspace_id else None
    if not pending:
        return {
            "scope": scope,
            "workspace_id": scope_workspace.id if scope_workspace else None,
            "workspace_name": scope_workspace.name if scope_workspace else None,
            "total_installations": 0,
            "eligible_installations": 0,
            "skipped_view_only": plan["skipped_view_only"],
            "skipped_active": plan["skipped_active"],
            "requires_acknowledgement": False,
            "workflow_count": 0,
            "workflows_to_update": 0,
            "workflows_blocked": 0,
            "credential_blocked_workspaces": 0,
            "groups": [],
        }

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    workflow_ids: set[str] = set()
    requires_acknowledgement = False
    for installation, target in pending:
        preview = preview_upgrade(
            db,
            installation,
            target_version=target.version,
            migrate_workflows=True,
            actor_user_id=getattr(user, "id", None),
        )
        key = (installation.connector_key, target.version)
        group = groups.get(key)
        if group is None:
            group = {
                "connector_key": installation.connector_key,
                "display_name": _connector_display_name(installation.connector_key),
                "to_version": target.version,
                "from_versions": Counter(),
                "count": 0,
                "workspace_count": 0,
                "workspaces": [],
                "workflow_count": 0,
                "workflows_to_update": 0,
                "workflows_blocked": 0,
                "credential_blocked_workspaces": 0,
                "requires_acknowledgement": False,
                "breaking_changes": [],
                "releases": [],
            }
            groups[key] = group
        from_version = installation.active_version
        group["from_versions"][from_version] += 1
        group["count"] += 1
        group["workspace_count"] += 1
        if len(group["workspaces"]) < 25:
            ws = workspace_by_id.get(installation.workspace_id)
            group["workspaces"].append({"id": installation.workspace_id, "name": ws.name if ws else installation.workspace_id})
        affected = int(preview["summary"]["affected_workflow_count"] or 0)
        group["workflow_count"] += affected
        blocked = int(preview["summary"]["blocked_workflow_count"] or 0)
        group["workflows_blocked"] += blocked
        if preview["credential_blocking"]:
            group["credential_blocked_workspaces"] += 1
        if migrate_workflows and preview["migratable"]:
            group["workflows_to_update"] += affected
        if preview["requires_acknowledgement"]:
            requires_acknowledgement = True
            group["requires_acknowledgement"] = True
        for text in list(preview.get("declared_breaking_changes") or []) + list(
            preview.get("detected_breaking_changes") or []
        ):
            if isinstance(text, dict):
                text = text.get("title") or text.get("description") or str(text)
            text = str(text)
            if text and text not in group["breaking_changes"]:
                group["breaking_changes"].append(text)
        for wf_id in preview.get("workflow_ids") or []:
            workflow_ids.add(str(wf_id))

    group_list: list[dict[str, Any]] = []
    for group in groups.values():
        from_counts = dict(group["from_versions"])
        group["from_versions"] = [
            {"version": version, "count": count}
            for version, count in sorted(
                from_counts.items(),
                key=lambda item: _version_sort_key(item[0]),
            )
        ]
        group["releases"] = _release_notes_between(
            db,
            group["connector_key"],
            from_versions=list(from_counts.keys()),
            target_version=group["to_version"],
        )
        group_list.append(group)
    group_list.sort(key=lambda item: item["display_name"].lower())

    return {
        "scope": scope,
        "workspace_id": scope_workspace.id if scope_workspace else None,
        "workspace_name": scope_workspace.name if scope_workspace else None,
        "total_installations": len(pending),
        "eligible_installations": len(pending),
        "skipped_view_only": plan["skipped_view_only"],
        "skipped_active": plan["skipped_active"],
        "requires_acknowledgement": requires_acknowledgement,
        "workflow_count": len(workflow_ids),
        "workflows_to_update": sum(group["workflows_to_update"] for group in group_list),
        "workflows_blocked": sum(group["workflows_blocked"] for group in group_list),
        "credential_blocked_workspaces": sum(
            group["credential_blocked_workspaces"] for group in group_list
        ),
        "groups": group_list,
    }


def start_bulk_update(
    db: Session,
    user: Any,
    *,
    workspace_id: str | None = None,
    migrate_workflows: bool = True,
    acknowledge_breaking_changes: bool = False,
) -> dict[str, Any]:
    plan = _pending_installations(db, user, workspace_id=workspace_id)
    pending = plan["pending"]
    if not pending:
        raise ConnectorValidationError("No pending connector updates are available to apply.")

    # Evaluate every target first so an unacknowledged breaking change never
    # leaves a half-created batch behind.
    previews: dict[str, dict[str, Any]] = {}
    for installation, target in pending:
        preview = preview_upgrade(
            db,
            installation,
            target_version=target.version,
            migrate_workflows=bool(migrate_workflows),
            actor_user_id=getattr(user, "id", None),
        )
        if preview["requires_acknowledgement"] and not acknowledge_breaking_changes:
            raise ConnectorBreakingChangeError(
                "One or more connector updates contain breaking changes. Review and acknowledge them before updating all.",
                detail={
                    "connector_key": installation.connector_key,
                    "workspace_id": installation.workspace_id,
                    "detected_breaking_changes": preview.get("detected_breaking_changes") or [],
                },
            )
        previews[installation.id] = preview

    batch_id = f"cbulk_{uuid.uuid4().hex[:12]}"
    created_requests = 0
    skipped_errors: list[dict[str, Any]] = []
    for installation, target in pending:
        preview = previews[installation.id]
        do_migrate = bool(migrate_workflows and preview["migratable"])
        try:
            request, created = create_upgrade_request(
                db,
                installation,
                target_version=target.version,
                migrate_workflows=do_migrate,
                acknowledge_breaking_changes=acknowledge_breaking_changes,
                requested_by=getattr(user, "id", None),
                idempotency_key=_batch_key(batch_id, installation.id),
            )
            if created:
                created_requests += 1
                # Keep the requester's personal default/deferral in sync so the
                # bulk update actually clears their remaining update indicators.
                preference = db.scalar(
                    select(ConnectorUserPreference).where(
                        ConnectorUserPreference.workspace_id == installation.workspace_id,
                        ConnectorUserPreference.user_id == getattr(user, "id", None),
                        ConnectorUserPreference.connector_key == installation.connector_key,
                    )
                )
                if preference is not None:
                    changed = False
                    if (
                        preference.preferred_version
                        and is_valid_semver(preference.preferred_version)
                        and compare_versions(preference.preferred_version, target.version) < 0
                    ):
                        preference.preferred_version = target.version
                        changed = True
                    if (
                        preference.deferred_target_version
                        and compare_versions(target.version, preference.deferred_target_version) >= 0
                    ):
                        preference.deferred_target_version = None
                        preference.deferred_note = None
                        changed = True
                    if changed:
                        preference.updated_at = utcnow()
                        db.commit()
        except ConnectorUpgradeInProgressError:
            skipped_errors.append(
                {
                    "connector_key": installation.connector_key,
                    "workspace_id": installation.workspace_id,
                    "reason": "upgrade_in_progress",
                }
            )
        except ConnectorLifecycleError as exc:
            db.rollback()
            skipped_errors.append(
                {
                    "connector_key": installation.connector_key,
                    "workspace_id": installation.workspace_id,
                    "reason": exc.message,
                }
            )
            logger.exception(
                "bulk update skipped %s in %s",
                installation.connector_key,
                installation.workspace_id,
            )
    if not created_requests:
        raise ConnectorValidationError("No connector upgrades could be queued.")

    payload = get_bulk_update_status(db, user, batch_id)
    payload["skipped_view_only"] = plan["skipped_view_only"]
    payload["skipped_active"] = plan["skipped_active"]
    payload["skipped_errors"] = skipped_errors
    return payload


def _aggregate_status(counts: Counter[str], total: int) -> tuple[str, int]:
    processed = sum(
        counts[status]
        for status in (
            UPGRADE_STATUS_COMPLETED,
            UPGRADE_STATUS_FAILED,
            UPGRADE_STATUS_ROLLED_BACK,
            UPGRADE_STATUS_CANCELLED,
        )
    )
    active = sum(counts[status] for status in UPGRADE_ACTIVE_STATUSES)
    if total == 0:
        return "completed", 0
    if processed == total:
        return (
            "completed" if counts[UPGRADE_STATUS_COMPLETED] == total else "completed_with_errors",
            processed,
        )
    if active > 0 or processed > 0:
        return "running", processed
    return "queued", processed


def get_bulk_update_status(db: Session, user: Any, batch_id: str) -> dict[str, Any]:
    requests = list(
        db.scalars(
            select(ConnectorUpgradeRequest)
            .where(
                ConnectorUpgradeRequest.idempotency_key.like(_batch_like(batch_id)),
                ConnectorUpgradeRequest.requested_by == getattr(user, "id", None),
            )
            .order_by(ConnectorUpgradeRequest.created_at, ConnectorUpgradeRequest.id)
        ).all()
    )
    if not requests:
        raise ConnectorUpgradeNotFoundError("Bulk connector update batch not found.")

    installation_ids = {req.installation_id for req in requests}
    installations = {
        row.id: row
        for row in db.scalars(
            select(ConnectorInstallation).where(ConnectorInstallation.id.in_(installation_ids))
        ).all()
    }
    workspace_ids = {req.workspace_id for req in requests}
    workspaces = {
        row.id: row
        for row in db.scalars(select(Workspace).where(Workspace.id.in_(workspace_ids))).all()
    }

    status_counts: Counter[str] = Counter()
    group_map: dict[tuple[str, str], dict[str, Any]] = {}
    items: list[dict[str, Any]] = []
    progress_total = 0
    workflows_planned = 0
    workflows_updated = 0
    for request in requests:
        status_counts[request.status] += 1
        terminal = request.status in UPGRADE_TERMINAL_STATUSES
        if terminal:
            item_progress = 100
        else:
            item_progress = int(request.progress or 0)
        progress_total += item_progress
        workspace = workspaces.get(request.workspace_id)
        workflow_ids = list(request.workflow_ids_json or []) if request.migrate_workflows else []
        planned = len(workflow_ids)
        workflows_planned += planned
        if request.status == UPGRADE_STATUS_COMPLETED and request.migrate_workflows:
            workflows_updated += planned
        error = request.error_json if isinstance(request.error_json, dict) else None
        items.append(
            {
                "upgrade_id": request.id,
                "installation_id": request.installation_id,
                "connector_key": request.connector_key,
                "workspace_id": request.workspace_id,
                "workspace_name": workspace.name if workspace else request.workspace_id,
                "from_version": request.from_version,
                "to_version": request.to_version,
                "status": request.status,
                "progress": item_progress,
                "current_step": request.current_step,
                "migrate_workflows": bool(request.migrate_workflows),
                "workflows_planned": planned,
                "error": (
                    {
                        "code": error.get("code"),
                        "message": error.get("message"),
                    }
                    if error
                    else None
                ),
                "created_at": request.created_at.isoformat() if request.created_at else None,
                "completed_at": request.completed_at.isoformat() if request.completed_at else None,
            }
        )
        group_key = (request.connector_key, request.to_version)
        group = group_map.get(group_key)
        if group is None:
            impact = request.impact_json if isinstance(request.impact_json, dict) else {}
            group = {
                "connector_key": request.connector_key,
                "display_name": _connector_display_name(request.connector_key),
                "to_version": request.to_version,
                "from_versions": Counter(),
                "count": 0,
                "status_counts": Counter(),
                "workspace_names": [],
                "workflows_planned": 0,
                "workflows_updated": 0,
                "release": impact.get("target_release"),
            }
            group_map[group_key] = group
        group["from_versions"][request.from_version] += 1
        group["count"] += 1
        group["status_counts"][request.status] += 1
        if len(group["workspace_names"]) < 10:
            group["workspace_names"].append(workspace.name if workspace else request.workspace_id)
        group["workflows_planned"] += planned
        if request.status == UPGRADE_STATUS_COMPLETED and request.migrate_workflows:
            group["workflows_updated"] += planned

    # `progress_total` is per-item; active items contribute their current step.
    overall_progress = round(progress_total / len(requests)) if requests else 100
    overall_status, processed = _aggregate_status(status_counts, len(requests))
    groups: list[dict[str, Any]] = []
    for group in group_map.values():
        from_counts = dict(group["from_versions"])
        group["from_versions"] = [
            {"version": version, "count": count}
            for version, count in sorted(
                from_counts.items(), key=lambda item: _version_sort_key(item[0])
            )
        ]
        group["status_counts"] = dict(group["status_counts"])
        group["from_version"] = group["from_versions"][0]["version"] if group["from_versions"] else None
        group["releases"] = _release_notes_between(
            db,
            group["connector_key"],
            from_versions=list(from_counts.keys()),
            target_version=group["to_version"],
        )
        groups.append(group)
    groups.sort(key=lambda item: item["display_name"].lower())

    return {
        "batch_id": batch_id,
        "status": overall_status,
        "progress": overall_progress,
        "total": len(requests),
        "processed": processed,
        "active": sum(status_counts[status] for status in UPGRADE_ACTIVE_STATUSES),
        "completed": status_counts[UPGRADE_STATUS_COMPLETED],
        "failed": (
            status_counts[UPGRADE_STATUS_FAILED]
            + status_counts[UPGRADE_STATUS_ROLLED_BACK]
            + status_counts[UPGRADE_STATUS_CANCELLED]
        ),
        "status_counts": dict(status_counts),
        "workflows_planned": workflows_planned,
        "workflows_updated": workflows_updated,
        "items": items,
        "groups": groups,
    }
