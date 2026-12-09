"""Permanently delete a tenant and everything it owns.

Tenant deletion is intentionally explicit rather than relying on the
database's foreign keys: most tenant-owned tables were created without
``ON DELETE CASCADE`` because workflow history must normally be retained.
This module walks the dependency graph child-first so a superadmin can
irreversibly remove an entire tenant without leaving orphaned rows.

External data (object-store files and vector-store collections) is removed
best-effort after the database transaction commits; a storage outage must not
leave the tenant half-deleted in the database.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.models import (
    ApiRequestTelemetry,
    ApprovalRequest,
    AuditEvent,
    AuthSession,
    BrandingSetting,
    ConnectionAuthPolicy,
    ConnectorPack,
    Credential,
    CredentialAuditEvent,
    CredentialRecoveryJob,
    DataTable,
    DataTableColumn,
    DataTableRow,
    Environment,
    ErrorEvent,
    Execution,
    ExecutionEvent,
    ExecutionRetryHistory,
    ExecutionStep,
    FileRecord,
    GeneratedConnector,
    IdentityGroupAccess,
    IdentityOrganizationAccess,
    Job,
    MCPServer,
    NotificationPreference,
    NotificationRecord,
    OAuthState,
    Organization,
    OrganizationMember,
    OutboxEvent,
    PasswordResetToken,
    PollingTrigger,
    ProviderWebhookRegistration,
    RagCollection,
    ScimGroup,
    ScimGroupAccess,
    ScimGroupMember,
    ScheduleTrigger,
    StagedContactRecord,
    User,
    UserAPIKey,
    WebAuthnCredential,
    WebhookDelivery,
    WebhookTrigger,
    WorkflowAuthState,
    WorkflowRecord,
    WorkflowShare,
    WorkflowTemplate,
    WorkflowTest,
    WorkflowVersionRecord,
    Workspace,
    WorkspaceMember,
)
from app.services.tenants import tenant_user_ids

logger = logging.getLogger("tenants")

ACTIVE_EXECUTION_STATUSES = (
    "queued",
    "running",
    "cancelling",
    "waiting_approval",
    "waiting_auth",
)
ACTIVE_JOB_STATUSES = ("queued", "claimed")


class TenantPurgeError(Exception):
    """Raised when a tenant cannot be purged safely."""


def _in(column, values):
    return column.in_(values) if values else None


def _any_cond(*conditions):
    from sqlalchemy import false

    valid = [c for c in conditions if c is not None]
    return or_(*valid) if valid else false()


def _delete(db: Session, model, *conditions) -> int:
    conditions = tuple(condition for condition in conditions if condition is not None)
    if not conditions:
        return 0
    result = db.execute(delete(model).where(or_(*conditions)))
    return int(getattr(result, "rowcount", 0) or 0)


def _count(db: Session, model, *conditions) -> int:
    conditions = [condition for condition in conditions if condition is not None]
    if not conditions:
        return 0
    return int(
        db.scalar(select(func.count()).select_from(model).where(and_(*conditions)))
        or 0
    )


def _external_membership_user_ids(
    db: Session, org_id: str, user_ids: list[int]
) -> set[int]:
    """Users who also belong to another organization/workspace.

    A purge must not silently delete an account that is still needed in
    another tenant. The caller refuses the purge when this set is non-empty;
    an operator must remove those cross-tenant memberships first.
    """
    if not user_ids:
        return set()
    retained: set[int] = set(
        db.scalars(
            select(OrganizationMember.user_id).where(
                OrganizationMember.user_id.in_(user_ids),
                OrganizationMember.organization_id != org_id,
            )
        ).all()
    )
    retained.update(
        db.scalars(
            select(WorkspaceMember.user_id)
            .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
            .where(
                WorkspaceMember.user_id.in_(user_ids),
                Workspace.organization_id != org_id,
            )
        ).all()
    )
    retained.update(
        db.scalars(
            select(User.id).where(
                User.id.in_(user_ids),
                User.organization_id.is_not(None),
                User.organization_id != org_id,
            )
        ).all()
    )
    retained.update(
        db.scalars(
            select(User.id)
            .join(Workspace, Workspace.id == User.workspace_id)
            .where(
                User.id.in_(user_ids),
                Workspace.organization_id != org_id,
            )
        ).all()
    )
    return retained


def purge_tenant(
    db: Session,
    tenant: Organization,
    *,
    audit_user_id: int | None = None,
) -> dict[str, Any]:
    """Delete ``tenant`` and all rows/files/vectors owned by it.

    The caller must have already checked platform-superadmin access and tenant
    confirmation. The function commits once; on any failure the caller can
    rely on SQLAlchemy's transaction rollback semantics. When ``audit_user_id``
    is supplied, the ``tenant.purged`` audit event is inserted in the same
    transaction as the deletion (so a successful purge always has an audit
    record, and a failed audit insert rolls the purge back).
    """
    org_id = tenant.id
    user_ids = sorted(tenant_user_ids(db, org_id))
    external_user_ids = _external_membership_user_ids(db, org_id, user_ids)
    if external_user_ids:
        raise TenantPurgeError(
            "This tenant has user accounts that also belong to another tenant "
            "or workspace. Remove those memberships before purging."
        )
    protected_superadmins = _count(
        db, User, _in(User.id, user_ids), User.role == "superadmin"
    )
    if protected_superadmins:
        raise TenantPurgeError(
            "This tenant contains a platform superadmin account and cannot be purged."
        )
    ws_ids = list(
        db.scalars(select(Workspace.id).where(Workspace.organization_id == org_id)).all()
    )
    wf_conditions = [
        _in(WorkflowRecord.workspace_id, ws_ids),
        _in(WorkflowRecord.user_id, user_ids),
    ]
    wf_conditions = [condition for condition in wf_conditions if condition is not None]
    wf_ids = (
        list(
            db.scalars(
                select(WorkflowRecord.id).where(or_(*wf_conditions))
            ).all()
        )
        if wf_conditions
        else []
    )
    exec_conditions = [
        Execution.organization_id == org_id,
        _in(Execution.workspace_id, ws_ids),
        _in(Execution.workflow_id, wf_ids),
        _in(Execution.user_id, user_ids),
    ]
    exec_conditions = [condition for condition in exec_conditions if condition is not None]
    exec_ids = (
        list(
            db.scalars(select(Execution.id).where(or_(*exec_conditions))).all()
        )
        if exec_conditions
        else []
    )

    active_executions = (
        _count(
            db,
            Execution,
            _in(Execution.id, exec_ids),
            Execution.status.in_(ACTIVE_EXECUTION_STATUSES),
        )
        if exec_ids
        else 0
    )
    active_jobs = (
        _count(
            db,
            Job,
            _in(Job.execution_id, exec_ids),
            Job.status.in_(ACTIVE_JOB_STATUSES),
        )
        if exec_ids
        else 0
    )
    if active_executions or active_jobs:
        raise TenantPurgeError(
            "This tenant still has running or queued executions. "
            "Cancel them and try again."
        )

    data_table_ids = list(
        db.scalars(
            select(DataTable.id).where(
                _any_cond(
                    _in(DataTable.workspace_id, ws_ids),
                    _in(DataTable.user_id, user_ids),
                )
            )
        ).all()
    )
    scim_group_ids = list(
        db.scalars(select(ScimGroup.id).where(_any_cond(_in(ScimGroup.workspace_id, ws_ids)))).all()
    )
    file_keys = list(
        db.scalars(
            select(FileRecord.object_key).where(
                _any_cond(
                    _in(FileRecord.workspace_id, ws_ids),
                    _in(FileRecord.owner_user_id, user_ids),
                )
            )
        ).all()
    )
    rag_store_names = list(
        db.scalars(
            select(RagCollection.store_name).where(
                _any_cond(
                    _in(RagCollection.workspace_id, ws_ids),
                    _in(RagCollection.owner_user_id, user_ids),
                )
            )
        ).all()
    )
    pack_keys = list(
        db.scalars(
            select(ConnectorPack.connector_key).where(
                _any_cond(_in(ConnectorPack.installed_by, user_ids))
            )
        ).all()
    )
    credential_ids = list(
        db.scalars(
            select(Credential.id).where(_any_cond(_in(Credential.user_id, user_ids)))
        ).all()
    )

    counts = {
        "users": len(user_ids),
        "workspaces": len(ws_ids),
        "workflows": len(wf_ids),
        "executions": len(exec_ids),
        "credentials": len(credential_ids),
        "data_tables": len(data_table_ids),
        "files": len(file_keys),
        "knowledge_collections": len(rag_store_names),
    }

    error_conditions = [
        _in(ErrorEvent.user_id, user_ids),
        ErrorEvent.organization_id == org_id,
        _in(ErrorEvent.workspace_id, ws_ids),
        _in(ErrorEvent.workflow_id, wf_ids),
        _in(ErrorEvent.execution_id, exec_ids),
    ]
    error_event_ids = select(ErrorEvent.id).where(
        or_(*[condition for condition in error_conditions if condition is not None])
    )

    # Execution children.
    _delete(
        db,
        NotificationRecord,
        _in(NotificationRecord.user_id, user_ids),
        NotificationRecord.error_event_id.in_(error_event_ids),
    )
    _delete(
        db,
        ApprovalRequest,
        _in(ApprovalRequest.run_id, exec_ids),
        ApprovalRequest.organization_id == org_id,
        _in(ApprovalRequest.workspace_id, ws_ids),
        _in(ApprovalRequest.workflow_id, wf_ids),
        _in(ApprovalRequest.requested_by, user_ids),
        _in(ApprovalRequest.decided_by, user_ids),
    )
    _delete(
        db,
        ApiRequestTelemetry,
        _in(ApiRequestTelemetry.execution_id, exec_ids),
        ApiRequestTelemetry.organization_id == org_id,
        _in(ApiRequestTelemetry.workspace_id, ws_ids),
    )
    _delete(
        db,
        ExecutionStep,
        _in(ExecutionStep.execution_id, exec_ids),
        ExecutionStep.organization_id == org_id,
        _in(ExecutionStep.workspace_id, ws_ids),
    )
    _delete(db, ExecutionEvent, _in(ExecutionEvent.execution_id, exec_ids))
    _delete(db, StagedContactRecord, _in(StagedContactRecord.execution_id, exec_ids))
    _delete(db, Job, _in(Job.execution_id, exec_ids))
    _delete(
        db,
        ExecutionRetryHistory,
        _in(ExecutionRetryHistory.original_execution_id, exec_ids),
        _in(ExecutionRetryHistory.retry_execution_id, exec_ids),
        ExecutionRetryHistory.organization_id == org_id,
        _in(ExecutionRetryHistory.workspace_id, ws_ids),
        _in(ExecutionRetryHistory.initiated_by_user_id, user_ids),
    )
    _delete(
        db,
        ErrorEvent,
        *_conditions(error_conditions),
    )

    # Workflow children.
    _delete(
        db,
        WebhookDelivery,
        _in(WebhookDelivery.workflow_id, wf_ids),
        _in(WebhookDelivery.user_id, user_ids),
        _in(WebhookDelivery.execution_id, exec_ids),
    )
    _delete(
        db,
        ProviderWebhookRegistration,
        _in(ProviderWebhookRegistration.workflow_id, wf_ids),
        _in(ProviderWebhookRegistration.user_id, user_ids),
    )
    _delete(
        db,
        WebhookTrigger,
        _in(WebhookTrigger.workflow_id, wf_ids),
        _in(WebhookTrigger.user_id, user_ids),
    )
    _delete(
        db,
        ScheduleTrigger,
        _in(ScheduleTrigger.workflow_id, wf_ids),
        _in(ScheduleTrigger.user_id, user_ids),
    )
    _delete(
        db,
        PollingTrigger,
        _in(PollingTrigger.workflow_id, wf_ids),
        _in(PollingTrigger.user_id, user_ids),
    )
    _delete(
        db,
        WorkflowTest,
        _in(WorkflowTest.workflow_id, wf_ids),
        _in(WorkflowTest.user_id, user_ids),
    )
    _delete(db, WorkflowAuthState, _in(WorkflowAuthState.workflow_id, wf_ids))
    _delete(
        db,
        WorkflowVersionRecord,
        _in(WorkflowVersionRecord.workflow_id, wf_ids),
        _in(WorkflowVersionRecord.workspace_id, ws_ids),
        _in(WorkflowVersionRecord.user_id, user_ids),
    )
    _delete(
        db,
        WorkflowShare,
        _in(WorkflowShare.workflow_id, wf_ids),
        _in(WorkflowShare.user_id, user_ids),
    )
    _delete(db, WorkflowTemplate, _in(WorkflowTemplate.created_by, user_ids))
    _delete(db, Execution, _in(Execution.id, exec_ids))
    _delete(db, WorkflowRecord, _in(WorkflowRecord.id, wf_ids))

    # Workspace-scoped data.
    _delete(
        db,
        OutboxEvent,
        OutboxEvent.tenant_id == org_id,
        _in(OutboxEvent.workspace_id, ws_ids),
        _in(OutboxEvent.run_id, exec_ids),
    )
    _delete(db, DataTableRow, _in(DataTableRow.table_id, data_table_ids))
    _delete(db, DataTableColumn, _in(DataTableColumn.table_id, data_table_ids))
    _delete(
        db,
        DataTable,
        _in(DataTable.id, data_table_ids),
        _in(DataTable.workspace_id, ws_ids),
        _in(DataTable.user_id, user_ids),
    )
    _delete(db, Environment, _in(Environment.workspace_id, ws_ids))
    _delete(
        db,
        FileRecord,
        _in(FileRecord.workspace_id, ws_ids),
        _in(FileRecord.owner_user_id, user_ids),
    )
    _delete(
        db,
        RagCollection,
        _in(RagCollection.workspace_id, ws_ids),
        _in(RagCollection.owner_user_id, user_ids),
    )
    _delete(
        db,
        MCPServer,
        MCPServer.organization_id == org_id,
        _in(MCPServer.workspace_id, ws_ids),
        _in(MCPServer.created_by, user_ids),
    )
    _delete(db, ScimGroupMember, _in(ScimGroupMember.group_id, scim_group_ids), _in(ScimGroupMember.user_id, user_ids))
    _delete(db, ScimGroupAccess, _in(ScimGroupAccess.group_id, scim_group_ids), _in(ScimGroupAccess.user_id, user_ids))
    _delete(db, ScimGroup, _in(ScimGroup.id, scim_group_ids), _in(ScimGroup.workspace_id, ws_ids))
    _delete(
        db,
        IdentityGroupAccess,
        _in(IdentityGroupAccess.user_id, user_ids),
        _in(IdentityGroupAccess.workspace_id, ws_ids),
    )
    _delete(
        db,
        IdentityOrganizationAccess,
        _in(IdentityOrganizationAccess.user_id, user_ids),
        IdentityOrganizationAccess.organization_id == org_id,
    )

    # Credentials, notification and account data.
    _delete(
        db,
        ConnectionAuthPolicy,
        _in(ConnectionAuthPolicy.user_id, user_ids),
        ConnectionAuthPolicy.organization_id == org_id,
        _in(ConnectionAuthPolicy.workspace_id, ws_ids),
        _in(ConnectionAuthPolicy.credential_id, credential_ids),
    )
    _delete(
        db,
        CredentialRecoveryJob,
        _in(CredentialRecoveryJob.user_id, user_ids),
        _in(CredentialRecoveryJob.credential_id, credential_ids),
    )
    _delete(
        db,
        CredentialAuditEvent,
        _in(CredentialAuditEvent.user_id, user_ids),
        CredentialAuditEvent.organization_id == org_id,
        _in(CredentialAuditEvent.credential_id, credential_ids),
    )
    _delete(db, Credential, _in(Credential.user_id, user_ids))
    _delete(db, NotificationPreference, _in(NotificationPreference.user_id, user_ids))
    _delete(db, OAuthState, _in(OAuthState.user_id, user_ids))
    _delete(db, PasswordResetToken, _in(PasswordResetToken.user_id, user_ids))
    _delete(db, UserAPIKey, _in(UserAPIKey.user_id, user_ids))
    _delete(db, WebAuthnCredential, _in(WebAuthnCredential.user_id, user_ids))
    # Revoke sessions for every tenant user before accounts are removed.
    _delete(db, AuthSession, _in(AuthSession.user_id, user_ids))
    _delete(
        db,
        BrandingSetting,
        BrandingSetting.organization_id == org_id,
        _in(BrandingSetting.user_id, user_ids),
    )
    _delete(
        db,
        AuditEvent,
        _in(AuditEvent.user_id, user_ids),
        (AuditEvent.target_type.in_(("tenant", "organization")) & (AuditEvent.target_id == org_id)),
    )
    _delete(db, ConnectorPack, _in(ConnectorPack.installed_by, user_ids))
    _delete(db, GeneratedConnector, _in(GeneratedConnector.user_id, user_ids))

    # Memberships, then accounts/workspaces/tenant.
    _delete(
        db,
        OrganizationMember,
        OrganizationMember.organization_id == org_id,
        _in(OrganizationMember.user_id, user_ids),
    )
    _delete(
        db,
        WorkspaceMember,
        _in(WorkspaceMember.workspace_id, ws_ids),
        _in(WorkspaceMember.user_id, user_ids),
    )
    other_ws_conds = [User.workspace_id.in_(ws_ids)]
    if user_ids:
        other_ws_conds.append(~User.id.in_(user_ids))
    other_workspace_users = list(
        db.scalars(select(User.id).where(*other_ws_conds)).all()
    ) if ws_ids else []
    if other_workspace_users:
        db.execute(
            update(User)
            .where(User.id.in_(other_workspace_users))
            .values(workspace_id=None)
        )
    _delete(db, User, _in(User.id, user_ids))
    _delete(db, Workspace, _in(Workspace.id, ws_ids))
    _delete(db, Organization, Organization.id == org_id)

    if audit_user_id is not None:
        db.add(
            AuditEvent(
                user_id=audit_user_id,
                action="tenant.purged",
                target_type="tenant",
                target_id=org_id,
                detail=dict(counts),
            )
        )

    db.commit()

    # External stores are best-effort: DB rows are already gone.
    warnings: list[str] = []
    if file_keys:
        try:
            from app.objectstore.factory import get_object_store

            store = get_object_store()
            for object_key in file_keys:
                try:
                    store.delete(object_key)
                except Exception:  # noqa: BLE001 - best-effort cleanup
                    warnings.append(f"file:{object_key}")
        except Exception:  # noqa: BLE001
            warnings.append("object-store unavailable")
    if rag_store_names:
        try:
            from app.vectorstores import get_vector_store

            vector_store = get_vector_store()
            for store_name in rag_store_names:
                try:
                    vector_store.delete_collection(store_name)
                except Exception:  # noqa: BLE001
                    warnings.append(f"vectors:{store_name}")
        except Exception:  # noqa: BLE001
            warnings.append("vector-store unavailable")
    if pack_keys:
        try:
            from app.api.connector_packs import _cleanup_generated
            from app.services.connector_pack_runtime import clear_pack_cache

            for connector_key in pack_keys:
                try:
                    _cleanup_generated(connector_key)
                    clear_pack_cache(connector_key)
                except Exception:  # noqa: BLE001
                    warnings.append(f"connector-pack:{connector_key}")
        except Exception:  # noqa: BLE001
            warnings.append("connector-pack cleanup unavailable")

    if warnings:
        logger.warning("tenant purge %s completed with warnings: %s", org_id, warnings)

    return {**counts, "warnings": warnings}


def _conditions(values):
    return [value for value in values if value is not None]
