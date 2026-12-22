"""Credential ownership and sharing access rules.

Credentials are private by default. A credential can instead be owned by a
workspace (any member may use it; workspace editors/admins may manage it), and
individual users can be granted ``use`` or ``manage`` access through
``credential_shares``.

Secrets are never returned to the browser. These helpers answer one question:
may this user use or manage this credential?
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.credential import Credential, CredentialShare
from app.models.organization import Organization, OrganizationMember, Workspace, WorkspaceMember
from app.models.user import User
from app.services.tenants import is_superadmin, tenant_user_ids
from app.services.workspace_access import (
    tenant_admin_org_id,
    user_organization_id,
    workspace_can_view,
)

PERMISSION_USE = "use"
PERMISSION_MANAGE = "manage"
SHARE_PERMISSIONS = (PERMISSION_USE, PERMISSION_MANAGE)


def _workspace_can_edit(db: Session, workspace: Workspace, user_id: int) -> bool:
    """Canonical workspace edit/manage rule (mirrors app.api.access)."""
    actor = db.get(User, user_id)
    if actor is None:
        return False
    if is_superadmin(actor):
        return True
    if tenant_admin_org_id(db, actor) == workspace.organization_id:
        return True
    if workspace.creator_id == user_id:
        return True
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is not None and (
        (member.role or "") in ("owner", "admin", "editor")
        or (member.permission or "") in ("edit", "admin")
    ):
        return True
    if workspace.is_private:
        return False
    org_member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == workspace.organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    return bool(
        org_member is not None
        and (
            (org_member.role or "") in ("owner", "admin", "founder")
            or (org_member.permission or "") in ("edit", "admin")
        )
    )


def _workspace_permission(db: Session, workspace_id: str, user_id: int) -> str | None:
    """Return canonical workspace permission: manage, use, or None.

    Uses the same view/edit rules as the rest of the platform so private
    workspaces and org roles cannot leak credentials through a share.
    """
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        return None
    if not workspace_can_view(db, workspace_id, user_id):
        return None
    if _workspace_can_edit(db, workspace, user_id):
        return PERMISSION_MANAGE
    return PERMISSION_USE


def _credential_tenant_id(db: Session, rec: Credential) -> str | None:
    """Tenant that owns a credential, or None for platform-scoped owners."""
    if rec.owner_scope == "workspace" and rec.workspace_id:
        workspace = db.get(Workspace, rec.workspace_id)
        return workspace.organization_id if workspace is not None else None
    if not rec.user_id:
        return None
    owner = db.get(User, rec.user_id)
    if owner is None or is_superadmin(owner):
        return None
    return user_organization_id(db, owner)


def _direct_share_allowed(
    db: Session, rec: Credential, share: CredentialShare, user_id: int
) -> bool:
    """Direct user shares only apply while the target remains in-scope.

    Shares are created inside a tenant, so removing or moving a user to another
    organization must not leave them with permanent access to old credentials.
    Platform superadmins may still share across tenant scopes explicitly.
    """
    target = db.get(User, user_id)
    if target is None:
        return False
    if is_superadmin(target):
        return True
    if rec.user_id:
        owner = db.get(User, rec.user_id)
        if owner is not None and is_superadmin(owner):
            return True
    if share.created_by:
        creator = db.get(User, share.created_by)
        if creator is not None and is_superadmin(creator):
            return True
    credential_tenant = _credential_tenant_id(db, rec)
    target_tenant = user_organization_id(db, target)
    return bool(
        credential_tenant
        and target_tenant
        and credential_tenant == target_tenant
    )


def _share_for(
    db: Session, rec: Credential, user_id: int, workspace_ids: set[str]
) -> CredentialShare | None:
    stmt = select(CredentialShare).where(CredentialShare.credential_id == rec.id)
    shares = db.scalars(stmt).all()
    best: CredentialShare | None = None
    for share in shares:
        if share.target_user_id == user_id:
            if not _direct_share_allowed(db, rec, share, user_id):
                continue
            if share.permission == PERMISSION_MANAGE:
                return share
            best = best or share
        elif share.target_workspace_id and share.target_workspace_id in workspace_ids:
            if share.permission == PERMISSION_MANAGE:
                return share
            best = best or share
    return best


def accessible_workspace_ids(db: Session, user_id: int) -> set[str]:
    """Workspaces the user can actually view under canonical access rules.

    Private workspaces are limited to their creator/members and tenant admins;
    ordinary organization members only gain access to non-private workspaces.
    This is the set used when evaluating workspace-targeted credential shares.
    """
    actor = db.get(User, user_id)
    if actor is None:
        return set()
    if is_superadmin(actor):
        return set(db.scalars(select(Workspace.id)).all())
    created = set(
        db.scalars(select(Workspace.id).where(Workspace.creator_id == user_id)).all()
    )
    member = set(
        db.scalars(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
        ).all()
    )
    org_ids = set(
        db.scalars(
            select(OrganizationMember.organization_id).where(
                OrganizationMember.user_id == user_id
            )
        ).all()
    )
    org_ids.update(
        db.scalars(select(Organization.id).where(Organization.founder_id == user_id)).all()
    )
    if user_organization_id(db, actor):
        org_ids.add(user_organization_id(db, actor) or "")
    candidate_ids = created | member
    if org_ids:
        candidate_ids |= set(
            db.scalars(
                select(Workspace.id).where(Workspace.organization_id.in_(org_ids))
            ).all()
        )
    if not candidate_ids:
        return set()
    workspaces = db.scalars(
        select(Workspace).where(Workspace.id.in_(candidate_ids))
    ).all()
    return {
        workspace.id
        for workspace in workspaces
        if workspace_can_view(db, workspace.id, user_id)
    }


def shareable_user_ids(db: Session, actor_id: int) -> set[int]:
    """User ids the actor may directly share a credential with.

    Mirrors ``app.api.access.organization_user_ids``: superadmins may share
    platform-wide; tenant/personal users may share only within their own
    organization scope. Missing organization scope means self only.
    """
    actor = db.get(User, actor_id)
    if actor is None:
        return set()
    if is_superadmin(actor):
        return set(db.scalars(select(User.id)).all())
    org_id = user_organization_id(db, actor)
    if not org_id:
        return {actor.id}
    return tenant_user_ids(db, org_id) or {actor.id}


def workspace_can_manage(db: Session, workspace_id: str, user_id: int) -> bool:
    permission = _workspace_permission(db, workspace_id, user_id)
    return permission == PERMISSION_MANAGE


def workspace_can_use(db: Session, workspace_id: str, user_id: int) -> bool:
    return _workspace_permission(db, workspace_id, user_id) is not None


def credential_permission(db: Session, user_id: int, rec: Credential) -> str | None:
    """Effective permission for a credential: ``manage``, ``use``, or None."""
    if rec.user_id == user_id:
        return PERMISSION_MANAGE

    if rec.owner_scope == "workspace" and rec.workspace_id:
        permission = _workspace_permission(db, rec.workspace_id, user_id)
        if permission == PERMISSION_MANAGE:
            return PERMISSION_MANAGE
        if permission is not None:
            return PERMISSION_USE

    share = _share_for(db, rec, user_id, accessible_workspace_ids(db, user_id))
    if share is not None:
        return PERMISSION_MANAGE if share.permission == PERMISSION_MANAGE else PERMISSION_USE
    return None


def can_use(db: Session, user_id: int, rec: Credential) -> bool:
    return credential_permission(db, user_id, rec) is not None


def can_manage(db: Session, user_id: int, rec: Credential) -> bool:
    return credential_permission(db, user_id, rec) == PERMISSION_MANAGE


def require_use(db: Session, user_id: int, rec: Credential) -> None:
    from app.credentials.service import CredentialError

    if not can_use(db, user_id, rec):
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")


def require_manage(db: Session, user_id: int, rec: Credential) -> None:
    from app.credentials.service import CredentialError

    if not can_manage(db, user_id, rec):
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")


def list_accessible(db: Session, user_id: int, *, include_oauth_config: bool = False) -> list[Credential]:
    """All credentials the user can use, newest first.

    Query is intentionally broad (owned, workspace, shared) and then filtered
    through ``credential_permission`` so the rules remain single-sourced.
    """
    workspace_ids = accessible_workspace_ids(db, user_id)
    owned_ids = set(
        db.scalars(select(Credential.id).where(Credential.user_id == user_id)).all()
    )
    workspace_cred_ids = set(
        db.scalars(
            select(Credential.id).where(
                Credential.owner_scope == "workspace",
                Credential.workspace_id.in_(workspace_ids or {"__none__"}),
            )
        ).all()
    )
    shared_ids = set(
        db.scalars(
            select(CredentialShare.credential_id).where(
                (CredentialShare.target_user_id == user_id)
                | (CredentialShare.target_workspace_id.in_(workspace_ids or {"__none__"}))
            )
        ).all()
    )
    ids = owned_ids | workspace_cred_ids | shared_ids
    if not ids:
        return []
    rows = db.scalars(select(Credential).where(Credential.id.in_(ids))).all()
    visible = [
        rec
        for rec in rows
        if (include_oauth_config or not rec.type.endswith("_oauth_config"))
        and can_use(db, user_id, rec)
    ]
    return sorted(visible, key=lambda r: r.created_at, reverse=True)
