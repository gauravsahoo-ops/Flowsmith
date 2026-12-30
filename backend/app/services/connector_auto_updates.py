"""Automatic propagation of published connector releases.

Publishing a new connector release is the release trigger for every existing
workspace installation. Safe upgrades are queued as ordinary system-initiated
:class:`ConnectorUpgradeRequest` rows (``requested_by=None``) so the existing
12-step state machine handles snapshots, workflow migrations, validation,
activation, rollback and audit history.

Safety is intentionally preserved for releases that cannot be applied
unattended: breaking changes, incompatible workflows or credential problems
are recorded as blocked instead of forcing a risky migration. Those
installations keep their current version and continue to show the normal
update notification so a workspace editor can review and apply the update.
"""

from __future__ import annotations

import logging
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit import log_event
from app.config import get_settings
from app.connectors.versioning.semver import compare_versions
from app.models import (
    ConnectorInstallation,
    ConnectorUpgradeRequest,
    Organization,
    Workspace,
)
from app.models.connector_lifecycle import (
    RELEASE_STATUS_ACTIVE,
    UPGRADE_ACTIVE_STATUSES,
)
from app.services.connector_errors import (
    ConnectorLifecycleError,
    ConnectorUpgradeInProgressError,
)
from app.services.connector_releases import (
    get_release,
    latest_release,
    release_integrity_ok,
)
from app.services.connector_upgrades import (
    create_upgrade_request,
    preview_upgrade,
)

logger = logging.getLogger("connector_auto_updates")

AUTO_UPGRADE_IDEMPOTENCY_PREFIX = "auto:"


def auto_upgrade_idempotency_key(
    connector_key: str, version: str, installation_id: str
) -> str:
    """Stable key so publishing/retrying propagation never duplicates work."""
    return f"{AUTO_UPGRADE_IDEMPOTENCY_PREFIX}{connector_key}:{version}:{installation_id}"[:128]


def _blocked_summary(blocked_items: list[dict[str, str]]) -> dict[str, Any]:
    reasons = Counter(item["reason"] for item in blocked_items)
    return {
        "blocked": len(blocked_items),
        "blocked_reasons": dict(sorted(reasons.items())),
        "blocked_items": blocked_items[:25],
    }


def _empty_stats(connector_key: str, version: str | None) -> dict[str, Any]:
    return {
        "connector_key": connector_key,
        "version": version,
        "queued": 0,
        "existing": 0,
        "in_progress": 0,
        "already_current": 0,
        "skipped": 0,
        "blocked": 0,
        "blocked_reasons": {},
        "blocked_items": [],
        "eligible": False,
    }


def propagate_release(
    db: Session,
    connector_key: str,
    version: str | None = None,
    *,
    triggered_by: int | None = None,
) -> dict[str, Any]:
    """Queue automatic upgrades for installations behind a published release.

    Idempotent: each installation has one deterministic idempotency key per
    connector version. Running propagation twice, or concurrently from the
    API and deployment pipeline, creates at most one upgrade request per
    installation and target version.
    """
    if not bool(getattr(get_settings(), "connector_auto_update_enabled", True)):
        return _empty_stats(connector_key, version)
    if version is None:
        release = latest_release(db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,))
    else:
        release = get_release(db, connector_key, version)

    stats = _empty_stats(
        connector_key, release.version if release is not None else version
    )
    if release is None:
        return stats
    latest_active = latest_release(db, connector_key, statuses=(RELEASE_STATUS_ACTIVE,))
    if latest_active is not None and compare_versions(latest_active.version, release.version) > 0:
        # Publishing an older historical version must never move
        # installations backwards; propagate the newest active release.
        release = latest_active
        stats["version"] = release.version
    if release.status != RELEASE_STATUS_ACTIVE or not release_integrity_ok(release):
        logger.warning(
            "auto-update skipped for %s@%s: release is not active/integrity-verified",
            connector_key,
            release.version,
        )
        return stats
    stats["eligible"] = True

    install_ids = list(
        db.scalars(
            select(ConnectorInstallation.id)
            .where(ConnectorInstallation.connector_key == connector_key)
            .order_by(ConnectorInstallation.workspace_id, ConnectorInstallation.id)
        ).all()
    )
    blocked_items: list[dict[str, str]] = []
    for installation_id in install_ids:
        installation = db.get(ConnectorInstallation, installation_id)
        if installation is None:
            continue
        if compare_versions(installation.active_version, release.version) >= 0:
            stats["already_current"] += 1
            continue

        workspace = db.get(Workspace, installation.workspace_id)
        if workspace is None or workspace.organization_id != installation.organization_id:
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": "workspace_mismatch",
                }
            )
            continue
        organization = db.get(Organization, installation.organization_id)
        if organization is not None and not organization.is_active:
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": "organization_inactive",
                }
            )
            continue

        active = db.scalar(
            select(ConnectorUpgradeRequest.id).where(
                ConnectorUpgradeRequest.installation_id == installation.id,
                ConnectorUpgradeRequest.status.in_(list(UPGRADE_ACTIVE_STATUSES)),
            )
        )
        if active is not None:
            stats["in_progress"] += 1
            continue

        try:
            preview = preview_upgrade(
                db,
                installation,
                target_version=release.version,
                migrate_workflows=True,
            )
        except ConnectorLifecycleError as exc:
            db.rollback()
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": f"preview_failed:{exc.code}",
                }
            )
            continue
        except Exception:
            db.rollback()
            logger.exception(
                "auto-update preview failed for %s in workspace %s",
                connector_key,
                installation.workspace_id,
            )
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": "preview_failed",
                }
            )
            continue

        if preview.get("requires_acknowledgement"):
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": "breaking_change_requires_review",
                }
            )
            continue
        if not preview.get("migratable"):
            reason = (
                "credential_validation_failed"
                if preview.get("credential_blocking")
                else "workflow_incompatible"
            )
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": reason,
                }
            )
            continue

        try:
            request, created = create_upgrade_request(
                db,
                installation,
                target_version=release.version,
                migrate_workflows=True,
                acknowledge_breaking_changes=False,
                requested_by=None,
                idempotency_key=auto_upgrade_idempotency_key(
                    connector_key, release.version, installation.id
                ),
            )
        except ConnectorUpgradeInProgressError:
            db.rollback()
            stats["in_progress"] += 1
            continue
        except ConnectorLifecycleError as exc:
            db.rollback()
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": f"queue_failed:{exc.code}",
                }
            )
            continue
        except Exception:
            db.rollback()
            logger.exception(
                "auto-update queue failed for %s in workspace %s",
                connector_key,
                installation.workspace_id,
            )
            blocked_items.append(
                {
                    "installation_id": installation.id,
                    "workspace_id": installation.workspace_id,
                    "reason": "queue_failed",
                }
            )
            continue

        if created:
            stats["queued"] += 1
            logger.info(
                "auto-update queued %s %s -> %s for workspace %s (request %s)",
                connector_key,
                request.from_version,
                request.to_version,
                installation.workspace_id,
                request.id,
            )
        else:
            stats["existing"] += 1

    stats.update(_blocked_summary(blocked_items))
    stats["skipped"] = stats["in_progress"] + stats["already_current"]
    if stats["queued"] or stats["blocked"]:
        try:
            log_event(
                db,
                "connector.auto_update_propagated",
                target_type="connector_release",
                target_id=f"{connector_key}@{release.version}",
                user_id=triggered_by,
                detail={
                    "connector_key": connector_key,
                    "version": release.version,
                    "queued": stats["queued"],
                    "existing": stats["existing"],
                    "in_progress": stats["in_progress"],
                    "already_current": stats["already_current"],
                    "blocked": stats["blocked"],
                    "blocked_reasons": stats["blocked_reasons"],
                    "blocked_items": stats["blocked_items"],
                },
            )
        except Exception:
            logger.exception(
                "audit write failed for auto-update propagation %s@%s",
                connector_key,
                release.version,
            )
    return stats


def propagate_latest_release(
    db: Session, connector_key: str, *, triggered_by: int | None = None
) -> dict[str, Any]:
    """Propagate the latest active release for a connector (if any)."""
    return propagate_release(db, connector_key, None, triggered_by=triggered_by)
