"""Credential persistence + resolution (spec 12, 29).

API responses only ever contain metadata `{id, name, type}` (spec
12.1: frontend never sees decrypted data). Resolution decrypts
immediately before node execution and raises typed errors for missing
or undecryptable credentials.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import set_committed_value

from app.credentials import access
from app.credentials.external_secrets import ExternalSecretError, workspace_secret_configs
from app.credentials.registry import validate_data
from app.models.credential import Credential, CredentialUserConnection
from app.security.crypto import CredentialDecryptionError, decrypt_text, encrypt_text
from app.security.safe_http_client import get_safe_http_client

logger = logging.getLogger("credentials")


class CredentialError(Exception):
    """Typed credential failure (missing, wrong owner, undecryptable)."""

    def __init__(self, message: str, code: str = "CREDENTIALS_REQUIRED") -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def to_meta(rec: Credential, policy: Any = None) -> dict[str, Any]:
    meta: dict[str, Any] = {
        "id": rec.id,
        "name": rec.name,
        "type": rec.type,
        "owner_scope": rec.owner_scope or "user",
        "workspace_id": rec.workspace_id,
        "is_template": bool(getattr(rec, "is_template", False)),
        "last_tested_at": rec.last_tested_at.isoformat() if rec.last_tested_at else None,
        "last_test_ok": rec.last_test_ok,
        "last_test_message": rec.last_test_message,
        "last_used_at": rec.last_used_at.isoformat() if rec.last_used_at else None,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
        "updated_at": rec.updated_at.isoformat() if rec.updated_at else None,
    }
    if policy is not None:
        meta["state"] = policy.state
        meta["mode"] = policy.mode
        meta["last_authenticated_at"] = policy.last_authenticated_at.isoformat() if policy.last_authenticated_at else None
        meta["expires_at"] = policy.expires_at.isoformat() if policy.expires_at else None
        meta["consecutive_failures"] = policy.consecutive_failures
        meta["last_error_code"] = policy.last_error_code
        meta["expired"] = bool(policy.state in ("EXPIRING_SOON", "REAUTHORIZATION_REQUIRED", "AUTHENTICATION_FAILED", "MANUAL_ACTION_REQUIRED"))
    else:
        meta["state"] = "CONNECTED"
        meta["mode"] = "automatic"
        meta["expired"] = False
    return meta


def _auth_metadata(rec: Credential) -> dict[str, Any]:
    """Per-credential auth shape without exposing secrets.

    The credential *type* metadata says a connector supports OAuth, but an
    individual credential may be a private app token or an API key. The UI
    needs the per-credential truth to label the row and choose the correct
    reconnect action.
    """
    try:
        data = json.loads(decrypt_text(rec.data))
    except Exception:
        return {
            "auth_method": None,
            "credential_mode": "unknown",
            "can_reconnect": False,
            "supports_refresh": False,
        }

    private = bool(str(data.get("private_token") or "").strip())
    refresh = bool(str(data.get("refresh_token") or "").strip())
    access = bool(str(data.get("access_token") or "").strip())
    oauth = bool(data.get("oauth")) or refresh or access

    if private:
        # The HubSpot provider gives an explicit private token precedence
        # over a stale OAuth refresh token.
        mode, method = "private_token", "Private app token"
    elif refresh:
        mode, method = "oauth_refresh", "OAuth 2.0 + Refresh Token"
    elif oauth:
        mode, method = "oauth", "OAuth 2.0"
    elif any(data.get(key) for key in ("api_key", "token", "secret", "password")):
        mode, method = "api_key", "API Key"
    else:
        mode, method = "unknown", None

    can_reconnect = bool(refresh) or (
        rec.type == "salesforce" and bool(data.get("username") and data.get("password"))
    )
    refresh_expired = bool(data.get("refresh_token_expired"))
    token_expired = False
    raw_expires = data.get("expires_at")
    if raw_expires:
        try:
            token_expired = float(raw_expires) <= time.time()
        except (TypeError, ValueError):
            token_expired = False
    reauth_required = refresh_expired or (token_expired and not refresh and not private)
    return {
        "auth_method": method,
        "credential_mode": mode,
        "can_reconnect": can_reconnect and not private and not refresh_expired,
        "supports_refresh": bool(refresh) and not private and not refresh_expired,
        "token_expired": token_expired,
        "reauth_required": reauth_required,
    }


def list_for_user(db: Session, user_id: int) -> list[dict[str, Any]]:
    """List every credential the user may use (owned, workspace, shared).

    Returns metadata only; secrets are never serialized.
    """
    recs = access.list_accessible(db, user_id)
    if recs:
        connection_ids = set(
            db.scalars(
                select(CredentialUserConnection.credential_id).where(
                    CredentialUserConnection.user_id == user_id
                )
            ).all()
        )
        recs = [rec for rec in recs if rec.id not in connection_ids]
    if not recs:
        return []

    from app.models.connection_auth_policy import ConnectionAuthPolicy

    cred_ids = [r.id for r in recs]
    policies = {
        p.credential_id: p
        for p in db.scalars(
            select(ConnectionAuthPolicy).where(ConnectionAuthPolicy.credential_id.in_(cred_ids))
        ).all()
    }
    result = []
    for rec in recs:
        meta = {**to_meta(rec, policies.get(rec.id)), **_auth_metadata(rec)}
        meta["permission"] = access.credential_permission(db, user_id, rec)
        meta["is_owner"] = rec.user_id == user_id
        if getattr(rec, "is_template", False):
            conn = connection_for(db, rec.id, user_id)
            meta["end_user_connected"] = conn is not None
            meta["end_user_connection_id"] = conn.id if conn else None
            meta["end_user_connection_credential_id"] = conn.credential_id if conn else None
        if meta.get("reauth_required"):
            meta["expired"] = True
        elif meta.get("token_expired") and meta.get("state") == "CONNECTED":
            # Access token has expired while a refresh token or recovery policy is present:
            # surface EXPIRING_SOON so users and UI see non-fresh token health accurately.
            meta["state"] = "EXPIRING_SOON"
        result.append(meta)
    return result


def create_template_for_user(
    db: Session,
    user_id: int,
    name: str,
    cred_type: str,
    data: dict[str, Any],
    *,
    owner_scope: str = "user",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Create an end-user credential template (app config, no user tokens)."""
    if not isinstance(data, dict) or not data:
        raise CredentialError("Template configuration is required.", code="INVALID_TEMPLATE")
    if any(str(data.get(key) or "").strip() for key in ("access_token", "refresh_token")):
        raise CredentialError(
            "End-user templates must not contain access or refresh tokens.",
            code="INVALID_TEMPLATE",
        )
    try:
        from app.oauth_providers import PROVIDERS

        supported = {spec.credential_type for spec in PROVIDERS.values()}
    except Exception:
        supported = set()
    if cred_type not in supported:
        raise CredentialError(
            "End-user credentials support OAuth connectors only.",
            code="END_USER_OAUTH_ONLY",
        )
    if owner_scope not in ("user", "workspace"):
        raise CredentialError("owner_scope must be 'user' or 'workspace'.", code="INVALID_OWNER_SCOPE")
    if owner_scope == "workspace":
        if not workspace_id or not access.workspace_can_manage(db, workspace_id, user_id):
            raise CredentialError(
                "Workspace credential requires workspace edit access.",
                code="WORKSPACE_FORBIDDEN",
            )
    else:
        workspace_id = None
    blob = encrypt_text(json.dumps(data, ensure_ascii=False))
    rec = Credential(
        id=f"cred_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        name=name,
        type=cred_type,
        data=blob,
        owner_scope=owner_scope,
        workspace_id=workspace_id,
        is_template=True,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {
        **to_meta(rec),
        "permission": access.credential_permission(db, user_id, rec),
        "is_owner": True,
        "end_user_connected": False,
    }


def connection_for(db: Session, template_id: str, user_id: int) -> CredentialUserConnection | None:
    return db.scalar(
        select(CredentialUserConnection).where(
            CredentialUserConnection.template_id == template_id,
            CredentialUserConnection.user_id == user_id,
        )
    )


def connect_end_user(
    db: Session,
    template: Credential,
    user_id: int,
    data: dict[str, Any],
    *,
    name: str | None = None,
) -> Credential:
    """Create or update the caller's private connection to a template."""
    if not template.is_template:
        raise CredentialError("Credential is not an end-user template.", code="INVALID_TEMPLATE")
    access.require_use(db, user_id, template)
    try:
        template_data = json.loads(decrypt_text(template.data))
    except Exception:
        template_data = {}
    merged = {
        key: value
        for key, value in template_data.items()
        if key in ("client_id", "client_secret", "login_url", "instance_url", "tenant_id", "host", "user_type", "redirect_uri")
    }
    merged.update(data)
    normalized = validate_data(template.type, merged)
    blob = encrypt_text(json.dumps(normalized, ensure_ascii=False))
    connection = connection_for(db, template.id, user_id)
    rec = None
    if connection is not None:
        rec = db.get(Credential, connection.credential_id)
        if rec is None:
            connection = None
    if connection is not None and rec is not None:
        rec.data = blob
        if name:
            rec.name = name
    else:
        rec = Credential(
            id=f"cred_{uuid.uuid4().hex[:12]}",
            user_id=user_id,
            name=name or f"{template.name} ({user_id})",
            type=template.type,
            data=blob,
        )
        db.add(rec)
        db.flush()
        connection = CredentialUserConnection(
            id=f"cuconn_{uuid.uuid4().hex[:12]}",
            template_id=template.id,
            user_id=user_id,
            credential_id=rec.id,
        )
        db.add(connection)
    db.commit()
    db.refresh(rec)
    return rec


def list_end_user_connections(db: Session, user_id: int, template_id: str) -> list[dict[str, Any]]:
    from app.models import User

    template = db.get(Credential, template_id)
    if template is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, template)
    rows = db.scalars(
        select(CredentialUserConnection).where(CredentialUserConnection.template_id == template_id)
    ).all()
    out = []
    for row in rows:
        user = db.get(User, row.user_id)
        out.append(
            {
                "id": row.id,
                "user_id": row.user_id,
                "email": user.email if user else None,
                "credential_id": row.credential_id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
        )
    return out


def remove_end_user_connection(
    db: Session, user_id: int, template_id: str, connection_id: str
) -> None:
    template = db.get(Credential, template_id)
    if template is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, template)
    row = db.get(CredentialUserConnection, connection_id)
    if row is None or row.template_id != template_id:
        raise CredentialError("Connection not found.", code="CONNECTION_NOT_FOUND")
    rec = db.get(Credential, row.credential_id)
    db.delete(row)
    if rec is not None:
        db.delete(rec)
    db.commit()


def create_for_user(
    db: Session,
    user_id: int,
    name: str,
    cred_type: str,
    data: dict[str, Any],
    *,
    owner_scope: str = "user",
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Validate -> encrypt -> store. Returns metadata only."""
    normalized = validate_data(cred_type, data)
    if owner_scope not in ("user", "workspace"):
        raise CredentialError("owner_scope must be 'user' or 'workspace'.", code="INVALID_OWNER_SCOPE")
    if owner_scope == "workspace":
        if not workspace_id or not access.workspace_can_manage(db, workspace_id, user_id):
            raise CredentialError(
                "Workspace credential requires workspace edit access.",
                code="WORKSPACE_FORBIDDEN",
            )
    else:
        workspace_id = None
    blob = encrypt_text(json.dumps(normalized, ensure_ascii=False))
    rec = Credential(
        id=f"cred_{uuid.uuid4().hex[:12]}",
        user_id=user_id,
        name=name,
        type=cred_type,
        data=blob,
        owner_scope=owner_scope,
        workspace_id=workspace_id,
    )
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {
        **to_meta(rec),
        **_auth_metadata(rec),
        "permission": access.credential_permission(db, user_id, rec),
        "is_owner": True,
    }


def update_for_user(
    db: Session,
    user_id: int,
    credential_id: str,
    name: str | None = None,
    data: dict[str, Any] | None = None,
    *,
    owner_scope: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Rotate/update credential name or secrets without changing its credential ID, preserving workflows."""
    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, rec)
    if name is not None and name.strip():
        rec.name = name.strip()
    if owner_scope is not None:
        if owner_scope not in ("user", "workspace"):
            raise CredentialError("owner_scope must be 'user' or 'workspace'.", code="INVALID_OWNER_SCOPE")
        if owner_scope == "workspace":
            if not workspace_id or not access.workspace_can_manage(db, workspace_id, user_id):
                raise CredentialError(
                    "Workspace credential requires workspace edit access.",
                    code="WORKSPACE_FORBIDDEN",
                )
            rec.owner_scope = "workspace"
            rec.workspace_id = workspace_id
        else:
            rec.owner_scope = "user"
            rec.workspace_id = None
    if data is not None and data:
        try:
            existing = json.loads(decrypt_text(rec.data))
        except Exception:
            existing = {}
        # Ignore masked placeholder dots so unchanged secrets are preserved
        cleaned_data = {
            k: v for k, v in data.items()
            if not (isinstance(v, str) and ("\u2022" in v or v == "********"))
        }
        merged = {**existing, **cleaned_data}
        normalized = validate_data(rec.type, merged)
        rec.data = encrypt_text(json.dumps(normalized, ensure_ascii=False))
    db.commit()
    db.refresh(rec)
    return {
        **to_meta(rec),
        **_auth_metadata(rec),
        "permission": access.credential_permission(db, user_id, rec),
        "is_owner": rec.user_id == user_id,
    }



def _delete_template_connections(db: Session, template_id: str) -> None:
    rows = db.scalars(
        select(CredentialUserConnection).where(CredentialUserConnection.template_id == template_id)
    ).all()
    for row in rows:
        credential = db.get(Credential, row.credential_id)
        if credential is not None:
            db.delete(credential)
        db.delete(row)


def delete_for_user(db: Session, user_id: int, credential_id: str) -> None:
    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, rec)
    if getattr(rec, "is_template", False):
        _delete_template_connections(db, rec.id)
    db.delete(rec)
    db.commit()


async def logout_for_user(db: Session, user_id: int, credential_id: str) -> dict[str, Any]:
    """Revoke tokens on the upstream provider (if supported) and delete the credential completely."""
    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, rec)

    cred_type = rec.type
    cred_name = rec.name
    revoked = False
    provider_key = None

    try:
        decrypted = json.loads(decrypt_text(rec.data))
    except Exception:
        decrypted = {}

    if isinstance(decrypted, dict) and decrypted.get("oauth"):
        from app.config import get_settings
        from app.oauth_providers import PROVIDERS

        spec = next((s for s in PROVIDERS.values() if s.credential_type == cred_type), None)
        if spec and spec.revoke_token:
            provider_key = spec.key
            try:
                async with get_safe_http_client() as client:
                    revoked = await spec.revoke_token(client, get_settings(), decrypted)
            except Exception as exc:
                logger.warning("Revocation failed during logout for %s: %s", credential_id, exc)

    logout_url = ""
    if cred_type == "salesforce":
        base = (decrypted.get("instance_url") or decrypted.get("login_url") or "https://login.salesforce.com").rstrip("/")
        logout_url = f"{base}/secur/logout.jsp"
    elif "google" in cred_type:
        logout_url = "https://accounts.google.com/Logout"

    if getattr(rec, "is_template", False):
        _delete_template_connections(db, rec.id)

    db.delete(rec)
    db.commit()

    return {
        "id": credential_id,
        "name": cred_name,
        "type": cred_type,
        "provider": provider_key,
        "revoked": bool(revoked),
        "logout_url": logout_url,
        "message": f"Credential '{cred_name}' logged out and revoked completely.",
    }


def record_test_result(
    db: Session, credential_id: str, *, ok: bool, message: str = ""
) -> None:
    """Persist safe health metadata after a credential probe."""
    rec = db.get(Credential, credential_id)
    if rec is None:
        return
    rec.last_tested_at = datetime.now(UTC)
    rec.last_test_ok = bool(ok)
    rec.last_test_message = (message or "")[:500]
    db.commit()


def list_shares(db: Session, user_id: int, credential_id: str) -> list[dict[str, Any]]:
    from app.models import User, Workspace
    from app.models.credential import CredentialShare

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, user_id, rec)
    rows = db.scalars(
        select(CredentialShare).where(CredentialShare.credential_id == credential_id)
    ).all()
    out: list[dict[str, Any]] = []
    for row in rows:
        target = None
        kind = "user" if row.target_user_id else "workspace"
        if row.target_user_id:
            user = db.get(User, row.target_user_id)
            target = user.email if user else None
        elif row.target_workspace_id:
            workspace = db.get(Workspace, row.target_workspace_id)
            target = workspace.name if workspace else None
        out.append(
            {
                "id": row.id,
                "kind": kind,
                "target_user_id": row.target_user_id,
                "target_workspace_id": row.target_workspace_id,
                "target": target,
                "permission": row.permission,
            }
        )
    return out


def add_share(
    db: Session,
    actor_id: int,
    credential_id: str,
    *,
    target_user_id: int | None = None,
    target_workspace_id: str | None = None,
    permission: str = access.PERMISSION_USE,
) -> dict[str, Any]:
    from app.models import User, Workspace
    from app.models.credential import CredentialShare

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, actor_id, rec)
    if bool(target_user_id) == bool(target_workspace_id):
        raise CredentialError(
            "Choose exactly one share target (user or workspace).",
            code="INVALID_SHARE_TARGET",
        )
    if permission not in access.SHARE_PERMISSIONS:
        raise CredentialError("Invalid share permission.", code="INVALID_SHARE_PERMISSION")
    if target_user_id:
        target = db.get(User, target_user_id)
        if target is None:
            raise CredentialError("User not found.", code="SHARE_TARGET_NOT_FOUND")
        actor = db.get(User, actor_id)
        if actor and actor.organization_id:
            same_org = target.organization_id == actor.organization_id
            if not same_org:
                from app.models import OrganizationMember

                same_org = (
                    db.scalar(
                        select(OrganizationMember).where(
                            OrganizationMember.organization_id == actor.organization_id,
                            OrganizationMember.user_id == target_user_id,
                        )
                    )
                    is not None
                )
            if not same_org:
                raise CredentialError(
                    "You can only share with users in your organization.",
                    code="SHARE_TARGET_NOT_FOUND",
                )
        if target_user_id == rec.user_id:
            raise CredentialError("The owner already has full access.", code="INVALID_SHARE_TARGET")
    if target_workspace_id and db.get(Workspace, target_workspace_id) is None:
        raise CredentialError("Workspace not found.", code="SHARE_TARGET_NOT_FOUND")
    if target_workspace_id and not access.workspace_can_use(db, target_workspace_id, actor_id):
        raise CredentialError(
            "You can only share with a workspace you belong to.",
            code="SHARE_TARGET_NOT_FOUND",
        )

    existing = db.scalars(
        select(CredentialShare).where(
            CredentialShare.credential_id == credential_id,
            *(
                [CredentialShare.target_user_id == target_user_id]
                if target_user_id
                else [CredentialShare.target_workspace_id == target_workspace_id]
            ),
        )
    ).first()
    if existing is not None:
        existing.permission = permission
        row = existing
    else:
        row = CredentialShare(
            id=f"cshare_{uuid.uuid4().hex[:12]}",
            credential_id=credential_id,
            target_user_id=target_user_id,
            target_workspace_id=target_workspace_id,
            permission=permission,
            created_by=actor_id,
        )
        db.add(row)
    db.commit()
    db.refresh(row)
    return {
        "id": row.id,
        "credential_id": row.credential_id,
        "target_user_id": row.target_user_id,
        "target_workspace_id": row.target_workspace_id,
        "permission": row.permission,
    }


def remove_share(db: Session, actor_id: int, credential_id: str, share_id: str) -> None:
    from app.models.credential import CredentialShare

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    access.require_manage(db, actor_id, rec)
    row = db.get(CredentialShare, share_id)
    if row is None or row.credential_id != credential_id:
        raise CredentialError("Share not found.", code="SHARE_NOT_FOUND")
    db.delete(row)
    db.commit()


def reencrypt_all(db: Session) -> int:
    """Re-encrypt every stored credential with the CURRENT encryption
    key (run after prepending a new key to CREDENTIALS_ENCRYPTION_KEY
    to finish the rotation). Returns the number of credentials updated."""
    recs = db.scalars(select(Credential)).all()
    count = 0
    for rec in recs:
        try:
            plaintext = decrypt_text(rec.data)
        except CredentialDecryptionError:
            logger.error("credential %s skipped during re-encryption (cannot decrypt)", rec.id)
            continue
        rec.data = encrypt_text(plaintext)
        count += 1
    db.commit()
    return count


def _stamp_last_used(rec: Credential, now: datetime | None = None) -> None:
    """Persist last_used_at in a short, independent transaction.

    Resolving credentials happens inside async endpoints before they await
    external provider I/O. Flushing an UPDATE on the caller's session held
    the credential row lock across that network wait and serialized (or
    timed out) concurrent connector calls for the same credential. Commit the
    timestamp separately so no row lock outlives this function, while still
    updating the caller's ORM object in memory for existing assertions.
    """
    stamp = now or datetime.now(UTC)
    set_committed_value(rec, "last_used_at", stamp)
    stamp_db = None
    try:
        from app.db import get_session as _new_session

        stamp_db = _new_session()
        stamp_db.execute(
            update(Credential)
            .where(Credential.id == rec.id)
            .values(last_used_at=stamp)
        )
        stamp_db.commit()
    except Exception:
        if stamp_db is not None:
            try:
                stamp_db.rollback()
            except Exception:
                pass
        logger.debug(
            "could not persist last_used_at for credential %s", rec.id, exc_info=True
        )
    finally:
        if stamp_db is not None:
            stamp_db.close()


def resolve_credentials(db: Session, user_id: int, refs: dict[str, str]) -> dict[str, Any]:
    """Decrypt the credentials referenced by a node's `credentials` map.

    `refs` maps credential type -> credential id. Returns
    `{type: decrypted_data}` for each ref; raises CredentialError on the
    first missing/foreign/undecryptable reference or unimplemented connector.
    """
    from app.credentials.type_registry import get_credential_type_registry

    type_reg = get_credential_type_registry()
    resolved: dict[str, Any] = {}
    for cred_type, cred_id in refs.items():
        type_entry = type_reg.get(cred_type)
        if type_entry and not type_entry.get("implemented"):
            raise CredentialError(
                f"Connector '{cred_type}' unavailable — implementation pending.",
                code="CONNECTOR_UNAVAILABLE",
            )
        rec = db.get(Credential, cred_id)
        if rec is None:
            raise CredentialError(
                f"Credential '{cred_id}' for '{cred_type}' not found or not accessible.",
                code="CREDENTIALS_REQUIRED",
            )
        if not access.can_use(db, user_id, rec):
            raise CredentialError(
                f"Credential '{cred_id}' for '{cred_type}' not found or not accessible.",
                code="CREDENTIALS_REQUIRED",
            )
        if rec.type != cred_type:
            raise CredentialError(
                f"Credential '{rec.name}' is type '{rec.type}', expected '{cred_type}'.",
                code="CREDENTIALS_REQUIRED",
            )
        if getattr(rec, "is_template", False):
            connection = connection_for(db, rec.id, user_id)
            if connection is None:
                raise CredentialError(
                    f"Credential '{rec.name}' is an end-user template. Connect your account first.",
                    code="END_USER_CONNECTION_REQUIRED",
                )
            connected = db.get(Credential, connection.credential_id)
            if connected is None or not access.can_use(db, user_id, connected):
                raise CredentialError(
                    f"Credential '{rec.name}' has no usable connection for this user.",
                    code="END_USER_CONNECTION_REQUIRED",
                )
            try:
                template_data = json.loads(decrypt_text(rec.data))
            except Exception:
                template_data = {}
            rec = connected
            merged_template = {
                key: value
                for key, value in template_data.items()
                if key in ("client_id", "client_secret", "login_url", "instance_url", "tenant_id", "host", "user_type", "redirect_uri")
            }
            # Connection token data wins; template app config fills gaps.
            _stamp_last_used(rec)
            try:
                connected_data = json.loads(decrypt_text(rec.data))
            except Exception as exc:
                raise CredentialError(
                    f"Credential '{rec.name}' could not be decrypted.",
                    code="CREDENTIALS_REQUIRED",
                ) from exc
            connected_data = {**merged_template, **connected_data}
            from app.credentials.external_secrets import resolve_refs

            configs = workspace_secret_configs(db, rec.workspace_id)
            connected_data = resolve_refs(connected_data, configs)
            connected_data["_credential_id"] = rec.id
            resolved[cred_type] = connected_data
            continue
        _stamp_last_used(rec)
        try:
            decrypted = json.loads(decrypt_text(rec.data))
            from app.credentials.external_secrets import resolve_refs

            decrypted = resolve_refs(decrypted, workspace_secret_configs(db, rec.workspace_id))
            if isinstance(decrypted, dict):
                decrypted["_credential_id"] = cred_id
            resolved[cred_type] = decrypted
        except ExternalSecretError as exc:
            raise CredentialError(str(exc), code="EXTERNAL_SECRET_MISSING") from exc
        except (CredentialDecryptionError, json.JSONDecodeError) as exc:
            logger.error("credential %s for user %s could not be decrypted", cred_id, user_id)
            raise CredentialError(
                f"Credential '{rec.name}' could not be decrypted.",
                code="CREDENTIALS_REQUIRED",
            ) from exc
    return resolved
