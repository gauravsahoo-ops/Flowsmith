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
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.credentials.registry import validate_data
from app.models.credential import Credential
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
    meta: dict[str, Any] = {"id": rec.id, "name": rec.name, "type": rec.type}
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
    recs = db.scalars(
        select(Credential).where(
            Credential.user_id == user_id,
            ~Credential.type.endswith("_oauth_config"),
        ).order_by(Credential.created_at.desc())
    ).all()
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
        if meta.get("reauth_required"):
            meta["expired"] = True
        elif meta.get("token_expired") and meta.get("state") == "CONNECTED":
            # Access token has expired while a refresh token or recovery policy is present:
            # surface EXPIRING_SOON so users and UI see non-fresh token health accurately.
            meta["state"] = "EXPIRING_SOON"
        result.append(meta)
    return result


def create_for_user(db: Session, user_id: int, name: str, cred_type: str, data: dict[str, Any]) -> dict[str, Any]:
    """Validate -> encrypt -> store. Returns metadata only."""
    normalized = validate_data(cred_type, data)
    blob = encrypt_text(json.dumps(normalized, ensure_ascii=False))
    rec = Credential(id=f"cred_{uuid.uuid4().hex[:12]}", user_id=user_id, name=name, type=cred_type, data=blob)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {**to_meta(rec), **_auth_metadata(rec)}


def update_for_user(db: Session, user_id: int, credential_id: str, name: str | None = None, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Rotate/update credential name or secrets without changing its credential ID, preserving workflows."""
    rec = db.get(Credential, credential_id)
    if rec is None or rec.user_id != user_id:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    if name is not None and name.strip():
        rec.name = name.strip()
    if data is not None and data:
        try:
            existing = json.loads(decrypt_text(rec.data))
        except Exception:
            existing = {}
        # Ignore masked placeholder dots so unchanged secrets are preserved
        cleaned_data = {
            k: v for k, v in data.items()
            if not (isinstance(v, str) and ("••••" in v or v == "********"))
        }
        merged = {**existing, **cleaned_data}
        normalized = validate_data(rec.type, merged)
        rec.data = encrypt_text(json.dumps(normalized, ensure_ascii=False))
    db.commit()
    db.refresh(rec)
    return {**to_meta(rec), **_auth_metadata(rec)}



def delete_for_user(db: Session, user_id: int, credential_id: str) -> None:
    rec = db.get(Credential, credential_id)
    if rec is None or rec.user_id != user_id:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
    db.delete(rec)
    db.commit()


async def logout_for_user(db: Session, user_id: int, credential_id: str) -> dict[str, Any]:
    """Revoke tokens on the upstream provider (if supported) and delete the credential completely."""
    rec = db.get(Credential, credential_id)
    if rec is None or rec.user_id != user_id:
        raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")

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
        if rec is None or rec.user_id != user_id:
            raise CredentialError(
                f"Credential '{cred_id}' for '{cred_type}' not found or not yours.",
                code="CREDENTIALS_REQUIRED",
            )
        if rec.type != cred_type:
            raise CredentialError(
                f"Credential '{rec.name}' is type '{rec.type}', expected '{cred_type}'.",
                code="CREDENTIALS_REQUIRED",
            )
        try:
            decrypted = json.loads(decrypt_text(rec.data))
            if isinstance(decrypted, dict):
                decrypted["_credential_id"] = cred_id
            resolved[cred_type] = decrypted
        except (CredentialDecryptionError, json.JSONDecodeError) as exc:
            logger.error("credential %s for user %s could not be decrypted", cred_id, user_id)
            raise CredentialError(
                f"Credential '{rec.name}' could not be decrypted.",
                code="CREDENTIALS_REQUIRED",
            ) from exc
    return resolved
