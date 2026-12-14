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
from app.models.organization import OrganizationMember, Workspace, WorkspaceMember

PERMISSION_USE = "use"
PERMISSION_MANAGE = "manage"
SHARE_PERMISSIONS = (PERMISSION_USE, PERMISSION_MANAGE)


def _workspace_permission(db: Session, workspace_id: str, user_id: int) -> str | None:
    """Return the user's effective workspace permission, or None."""
    workspace = db.get(Workspace, workspace_id)
    if workspace is None:
        return None
    if workspace.creator_id == user_id:
        return PERMISSION_MANAGE
    member = db.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace_id,
            WorkspaceMember.user_id == user_id,
        )
    )
    if member is not None:
        return member.permission or PERMISSION_USE
    # Organization administrators can manage workspaces in their tenant.
    org_member = db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == workspace.organization_id,
            OrganizationMember.user_id == user_id,
        )
    )
    if org_member is not None and (org_member.permission or "") in ("admin", "edit"):
        return PERMISSION_MANAGE
    return None


def _share_for(
    db: Session, credential_id: str, user_id: int, workspace_ids: set[str]
) -> CredentialShare | None:
    stmt = select(CredentialShare).where(CredentialShare.credential_id == credential_id)
    shares = db.scalars(stmt).all()
    best: CredentialShare | None = None
    for share in shares:
        if share.target_user_id == user_id:
            if share.permission == PERMISSION_MANAGE:
                return share
            best = best or share
        elif share.target_workspace_id and share.target_workspace_id in workspace_ids:
            if share.permission == PERMISSION_MANAGE:
                return share
            best = best or share
    return best


def accessible_workspace_ids(db: Session, user_id: int) -> set[str]:
    """Workspaces the user can see, including creator and org membership."""
    created = set(
        db.scalars(select(Workspace.id).where(Workspace.creator_id == user_id)).all()
    )
    member = set(
        db.scalars(
            select(WorkspaceMember.workspace_id).where(WorkspaceMember.user_id == user_id)
        ).all()
    )
    org_ws = set(
        db.scalars(
            select(Workspace.id)
            .join(OrganizationMember, OrganizationMember.organization_id == Workspace.organization_id)
            .where(OrganizationMember.user_id == user_id)
        ).all()
    )
    return created | member | org_ws


def workspace_can_manage(db: Session, workspace_id: str, user_id: int) -> bool:
    permission = _workspace_permission(db, workspace_id, user_id)
    return permission in ("admin", "edit", PERMISSION_MANAGE)


def workspace_can_use(db: Session, workspace_id: str, user_id: int) -> bool:
    return _workspace_permission(db, workspace_id, user_id) is not None


def credential_permission(db: Session, user_id: int, rec: Credential) -> str | None:
    """Effective permission for a credential: ``manage``, ``use``, or None."""
    if rec.user_id == user_id:
        return PERMISSION_MANAGE

    if rec.owner_scope == "workspace" and rec.workspace_id:
        permission = _workspace_permission(db, rec.workspace_id, user_id)
        if permission in ("admin", "edit"):
            return PERMISSION_MANAGE
        if permission is not None:
            return PERMISSION_USE

    share = _share_for(db, rec.id, user_id, accessible_workspace_ids(db, user_id))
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
