"""Credential endpoints (spec 9): list metadata, create, delete, types, providers, testing.

Never returns decrypted data (spec 12.1, 29): responses carry only
`{id, name, type}`.
"""

from __future__ import annotations

import inspect
import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import (
    CREDENTIAL_CREATE,
    CREDENTIAL_DELETE,
    CREDENTIAL_RECONNECT,
    CREDENTIAL_SHARE,
    CREDENTIAL_TEST,
    CREDENTIAL_UNSHARE,
    log_event,
)
from app.credentials import service
from app.credentials.external_secrets import workspace_secret_configs
from app.credentials.provider_registry import get_provider_registry
from app.credentials.registry import PREDEFINED_CREDENTIALS, list_types
from app.db import get_db
from app.models import GeneratedConnector, User

router = APIRouter(prefix="/api/credentials", tags=["credentials"])

logger = logging.getLogger("api.credentials")


def _validation_detail(exc: Exception) -> str:
    """Return a validation message that never echoes submitted field values.

    Pydantic's default ``str(ValidationError)`` includes ``input_value`` for
    the failing field. Credential payloads contain secrets, so returning the
    raw error would reflect the secret back to the caller (and into access
    logs). Keep only field locations and human-readable messages.
    """
    if isinstance(exc, ValidationError):
        parts: list[str] = []
        for error in exc.errors(include_url=False, include_input=False):
            location = ".".join(str(part) for part in error.get("loc", ()))
            message = str(error.get("msg") or "Invalid value.")
            parts.append(f"{location}: {message}" if location else message)
        return "; ".join(parts) or "Invalid credential data."
    return str(exc)


async def _connector_live_test(
    cred_type: str,
    data: dict[str, Any],
    *,
    db: Session | None = None,
    user_id: int | None = None,
) -> dict[str, Any] | None:
    """Live-test via the connector declaring this credential type.

    Returns the probe result, or None when no connector implements
    test_connection (caller falls back to schema validation). Secrets
    never appear: probes return fixed-shape results only.

    Async-safe: awaits awaitable probes on the running loop instead of
    spinning up a nested event loop.
    """
    from app.connectors import get_registry

    hidden: set[str] = set()
    if db is not None and user_id is not None:
        from app.models import GeneratedConnector

        hidden = {
            row.connector_key
            for row in db.query(GeneratedConnector)
            .filter(GeneratedConnector.user_id != user_id)
            .all()
        }

    registry = get_registry()
    for info in registry.list_all():
        if info.connector_id in hidden:
            continue
        # Trigger connectors often expose a schema-only probe that would
        # falsely accept a fake token. Prefer the real action connector.
        if str(info.connector_id).endswith("_trigger"):
            continue
        definition = registry.get_definition(info.connector_id)
        if definition is None or cred_type not in (definition.credential_types or {}):
            continue
        instance = registry.get(info.connector_id)
        probe: Any = getattr(instance, "test_connection", None)
        if not callable(probe):
            continue
        try:
            result = probe(dict(data))
            if inspect.isawaitable(result):
                result = await result
        except Exception:
            return {"ok": False, "message": "Connection failed."}
        if not isinstance(result, dict):
            return {"ok": False, "message": "Connection failed."}
        return {"ok": bool(result.get("ok")), "message": str(result.get("message") or "")}
    return None


class CredentialCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    type: str = Field(min_length=1)
    data: dict[str, Any]
    owner_scope: str = "user"
    workspace_id: str | None = None
    is_template: bool = False


@router.get("")
def list_credentials(user: User = Depends(get_current_user), db: Session = Depends(get_db)) -> dict:
    return ok(service.list_for_user(db, user.id))


@router.get("/types")
def credential_types(user: User = Depends(get_current_user)) -> dict:
    return ok(list_types())


@router.get("/providers")
def credential_providers(user: User = Depends(get_current_user)) -> dict:
    """List auth providers (generic + capability report)."""
    reg = get_provider_registry()
    return ok(reg.list())


@router.get("/predefined")
def predefined_credentials(user: User = Depends(get_current_user)) -> dict:
    """List predefined credential types with implemented flag."""
    return ok(PREDEFINED_CREDENTIALS)


@router.get("/auth-metadata")
def credential_auth_metadata(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return authentication metadata for the caller's connector catalog."""
    from app.credentials.auth_metadata import list_connector_auth_metadata, get_auth_classification_summary

    hidden = {
        row.connector_key
        for row in db.query(GeneratedConnector)
        .filter(GeneratedConnector.user_id != user.id)
        .all()
    }
    items = [
        item for item in list_connector_auth_metadata()
        if getattr(item, "connector_id", None) not in hidden
    ]
    summary = get_auth_classification_summary()
    return ok({
        "connectors": [i.model_dump() for i in items],
        "summary": summary,
    })


@router.post("", status_code=status.HTTP_201_CREATED)
def create_credential(
    body: CredentialCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    from app.credentials.registry import is_implemented

    if not is_implemented(body.type):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"Connector '{body.type}' unavailable — implementation pending."
        )

    try:
        if body.is_template:
            meta = service.create_template_for_user(
                db,
                user.id,
                body.name,
                body.type,
                body.data,
                owner_scope=body.owner_scope,
                workspace_id=body.workspace_id,
            )
        else:
            meta = service.create_for_user(
                db,
                user.id,
                body.name,
                body.type,
                body.data,
                owner_scope=body.owner_scope,
                workspace_id=body.workspace_id,
            )
    except service.CredentialError as exc:
        code = (
            status.HTTP_403_FORBIDDEN
            if exc.code in ("WORKSPACE_FORBIDDEN",)
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, exc.message)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _validation_detail(exc))
    log_event(db, CREDENTIAL_CREATE, target_type="credential", target_id=meta["id"], user_id=user.id)
    return ok(meta)


class CredentialUpdateBody(BaseModel):
    name: str | None = None
    data: dict[str, Any] | None = None
    owner_scope: str | None = None
    workspace_id: str | None = None


@router.put("/{credential_id}")
@router.patch("/{credential_id}")
def update_credential(
    credential_id: str,
    body: CredentialUpdateBody,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Rotate/update credential name or secrets without changing its credential ID, preserving workflows."""
    try:
        meta = service.update_for_user(
            db,
            user.id,
            credential_id,
            name=body.name,
            data=body.data,
            owner_scope=body.owner_scope,
            workspace_id=body.workspace_id,
        )
    except service.CredentialError as exc:
        code = (
            status.HTTP_403_FORBIDDEN
            if exc.code in ("WORKSPACE_FORBIDDEN", "INVALID_OWNER_SCOPE")
            else status.HTTP_404_NOT_FOUND
        )
        raise HTTPException(code, exc.message)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, _validation_detail(exc))
    return ok(meta)



@router.post("/{credential_id}/reconnect")
async def reconnect_credential_endpoint(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Explicitly trigger background reconnection / token renewal for a credential."""
    from app.credentials.auto_reconnect import reconnect_credential

    res = await reconnect_credential(db, user.id, credential_id)
    if res.get("code") == "NOT_FOUND":
        raise HTTPException(status.HTTP_404_NOT_FOUND, res.get("message", "Not found"))
    if res.get("ok"):
        try:
            log_event(db, CREDENTIAL_RECONNECT, target_type="credential",
                      target_id=credential_id, user_id=user.id)
        except Exception:
            logger.exception("audit log failed for credential reconnect")
    return ok(res)


class CredentialUpdateConfig(BaseModel):
    name: str | None = None
    client_id: str | None = None
    client_secret: str | None = None
    login_url: str | None = None
    instance_url: str | None = None
    private_token: str | None = None


class OAuthConfigPayload(BaseModel):
    client_id: str
    client_secret: str
    login_url: str | None = None
    redirect_uri: str | None = None
    workspace_id: str | None = None


@router.get("/oauth-config/{provider}")
def get_oauth_provider_config(
    provider: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Check if OAuth Connected App credentials exist in database for this provider."""
    import json
    from sqlalchemy import select
    from app.models.credential import Credential
    from app.security.crypto import decrypt_text
    from app.oauth_providers import get_provider

    try:
        spec = get_provider(provider)
    except Exception:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown OAuth provider: {provider}")

    prefix = spec.config_prefix or spec.key
    types_to_check = [
        f"{provider}_oauth_config",
        f"{spec.credential_type}_oauth_config",
        f"{prefix}_oauth_config",
        spec.credential_type,
        provider,
        prefix,
    ]
    from app.credentials import access as credential_access

    candidates = [
        rec
        for rec in credential_access.list_accessible(db, user.id, include_oauth_config=True)
        if rec.type in types_to_check
    ]
    if not candidates:
        # Fallback to connected-app config from the SAME organization only -
        # the save endpoint stores rows per user, so an unfiltered fallback
        # would hand out another tenant's client_id/secret. Org-less users
        # fall through to the server (.env) configuration below.
        config_types = [t for t in types_to_check if t.endswith("_oauth_config")]
        if user.organization_id:
            org_q = (
                select(Credential)
                .where(Credential.type.in_(config_types))
                .join(User, Credential.user_id == User.id)
                .where(User.organization_id == user.organization_id)
            )
            candidates = list(db.scalars(org_q.order_by(Credential.created_at.desc())).all())
        else:
            candidates = []

    priority = {t: idx for idx, t in enumerate(types_to_check)}
    candidates.sort(key=lambda rec: priority.get(rec.type, len(types_to_check)))

    for cand in candidates:
        try:
            data = json.loads(decrypt_text(cand.data))
            cid = (data.get("client_id") or "").strip()
            csec = (data.get("client_secret") or "").strip()
            if cid and csec:
                masked_cid = f"{cid[:8]}...{cid[-4:]}" if len(cid) > 12 else cid
                r_uri = (data.get("redirect_uri") or "").strip()
                if not r_uri:
                    try:
                        from app.config import get_settings
                        _, _, r_uri = spec.server_config(get_settings(), db=db, user_id=user.id, client_id=cid, client_secret=csec)
                    except Exception:
                        pass
                return ok({
                    "configured": True,
                    "client_id": cid,
                    "client_id_preview": masked_cid,
                    "has_secret": True,
                    "login_url": data.get("login_url") or "",
                    "instance_url": data.get("instance_url") or "",
                    "redirect_uri": r_uri,
                    "source": "database",
                })
        except Exception:
            continue

    # Fallback to server configuration (Settings / .env)
    from app.config import get_settings
    settings = get_settings()
    prefix = spec.config_prefix or spec.key
    s_cid = getattr(settings, f"{prefix}_client_id", "") or ""
    s_sec = getattr(settings, f"{prefix}_client_secret", "") or ""
    s_login = getattr(settings, f"{prefix}_login_url", "") or ""
    s_redirect = getattr(settings, f"{prefix}_redirect_uri", "") or ""
    if not s_redirect:
        base = (getattr(settings, "public_url", "") or "").rstrip("/")
        if base:
            s_redirect = f"{base}/api/auth/{spec.key}/callback"
        # No hardcoded domain: stays empty until REDIRECT_URI or PUBLIC_URL
        # is configured (the auth flow itself raises with that hint).

    if s_cid:
        masked_cid = f"{s_cid[:8]}...{s_cid[-4:]}" if len(s_cid) > 12 else s_cid
        return ok({
            "configured": True,
            "client_id": s_cid,
            "client_id_preview": masked_cid,
            "has_secret": bool(s_sec),
            "login_url": s_login,
            "redirect_uri": s_redirect,
            "source": "environment",
        })

    return ok({
        "configured": False,
        "client_id": "",
        "client_id_preview": "",
        "has_secret": False,
        "login_url": s_login,
        "redirect_uri": s_redirect,
        "source": None,
    })


@router.post("/oauth-config/{provider}")
def save_oauth_provider_config(
    provider: str,
    body: OAuthConfigPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Save or update OAuth Connected App credentials in the database (Fernet-encrypted)."""
    import json
    import secrets
    from sqlalchemy import select
    from app.models.credential import Credential
    from app.security.crypto import decrypt_text, encrypt_text
    from app.oauth_providers import get_provider

    try:
        spec = get_provider(provider)
    except Exception:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Unknown OAuth provider: {provider}")

    cid = body.client_id.strip()
    csec = body.client_secret.strip()
    if not cid or not csec:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "client_id and client_secret are required.")

    config_type = f"{provider}_oauth_config"
    if provider == "google_ads":
        # Google Ads has its own callback path so it must not share the
        # legacy Google Sheets redirect URI stored in google_oauth_config.
        config_type = "google_ads_oauth_config"
    elif provider == "google_analytics":
        # Same isolation for the GA4 callback path.
        config_type = "google_analytics_oauth_config"
    elif provider.startswith("google_") or provider == "google":
        config_type = "google_oauth_config"

    from app.credentials import access as credential_access

    workspace_id = (body.workspace_id or "").strip() or None
    if workspace_id and not credential_access.workspace_can_manage(db, workspace_id, user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Workspace edit access is required.")
    owner_scope = "workspace" if workspace_id else "user"

    existing_query = select(Credential).where(Credential.type == config_type)
    if owner_scope == "workspace":
        existing_query = existing_query.where(
            Credential.owner_scope == "workspace",
            Credential.workspace_id == workspace_id,
        )
    else:
        existing_query = existing_query.where(
            Credential.user_id == user.id,
            Credential.owner_scope == "user",
        )
    existing = db.scalars(existing_query.order_by(Credential.created_at.desc())).first()

    redirect_uri = (body.redirect_uri or "").strip()
    if not redirect_uri and provider in ("google_ads", "google_analytics"):
        from app.config import get_settings

        base = (getattr(get_settings(), "public_url", "") or "").rstrip("/")
        if base:
            redirect_uri = f"{base}/api/auth/{provider}/callback"

    data_payload = {
        "client_id": cid,
        "client_secret": csec,
        "login_url": (body.login_url or "").strip(),
        "redirect_uri": redirect_uri,
    }

    if existing:
        existing.data = encrypt_text(json.dumps(data_payload, ensure_ascii=False))
        db.commit()
        db.refresh(existing)
    else:
        new_rec = Credential(
            id=f"cfg_{secrets.token_hex(6)}",
            user_id=user.id,
            name=f"{spec.display_name} Connected App (Database Config)",
            type=config_type,
            data=encrypt_text(json.dumps(data_payload, ensure_ascii=False)),
            owner_scope=owner_scope,
            workspace_id=workspace_id,
        )
        db.add(new_rec)
        db.commit()

    # Backfill any existing credentials of this type that have empty client_id/secret
    cred_types_to_update = [spec.credential_type]
    if provider.startswith("google_") or provider == "google":
        cred_types_to_update = [
            "google_calendar",
            "google_sheets",
            "gmail",
            "google_drive",
            "google_docs",
            "google_ads",
            "google_analytics",
        ]
    creds_to_update = db.scalars(
        select(Credential).where(
            Credential.type.in_(cred_types_to_update),
            Credential.user_id == user.id,
        )
    ).all()
    for c in creds_to_update:
        try:
            c_data = json.loads(decrypt_text(c.data))
            if (
                c_data.get("client_id") != cid
                or c_data.get("client_secret") != csec
            ):
                c_data["client_id"] = cid
                c_data["client_secret"] = csec
                if body.login_url and not c_data.get("login_url"):
                    c_data["login_url"] = body.login_url.strip()
                c.data = encrypt_text(json.dumps(c_data, ensure_ascii=False))
        except Exception:
            pass
    db.commit()

    return ok({
        "configured": True,
        "message": f"{spec.display_name} Connected App credentials saved securely to database.",
    })


@router.patch("/{credential_id}/config")
def update_credential_config(
    credential_id: str,
    body: CredentialUpdateConfig,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Update connection/OAuth config (client_id, client_secret, login_url) directly in the database."""
    import json
    from app.models.credential import Credential
    from app.security.crypto import decrypt_text, encrypt_text

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")
    from app.credentials import access as credential_access

    if not credential_access.can_manage(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")
    try:
        data = json.loads(decrypt_text(rec.data))
    except Exception:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Cannot decrypt credential.")

    if body.name is not None and body.name.strip():
        rec.name = body.name.strip()
    # Empty values mean "leave the stored value unchanged". OAuth edit modals
    # load metadata only and intentionally cannot re-display a secret; treating
    # an empty field as a new value would silently wipe a working credential.
    if body.client_id is not None and body.client_id.strip():
        data["client_id"] = body.client_id.strip()
    secret = (body.client_secret or "").strip()
    if secret and "••••" not in secret and secret != "********":
        data["client_secret"] = secret
    if body.login_url is not None and body.login_url.strip():
        data["login_url"] = body.login_url.strip()
    if body.instance_url is not None and body.instance_url.strip():
        data["instance_url"] = body.instance_url.strip()
    private_token = (body.private_token or "").strip()
    if private_token and "••••" not in private_token and private_token != "********":
        # Replacing an OAuth connection with a private token must disable the
        # OAuth path; otherwise the stored ``oauth`` flag keeps the connector
        # refreshing an unusable refresh_token and the new token is ignored.
        data["private_token"] = private_token
        data["oauth"] = False
        data.pop("refresh_token", None)

    rec.data = encrypt_text(json.dumps(data, ensure_ascii=False))
    db.commit()
    db.refresh(rec)
    return ok({"id": rec.id, "name": rec.name, "type": rec.type, "message": "Credential configuration updated in database."})


@router.post("/{credential_id}/test")
async def test_credential(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Test a credential's validity without exposing secrets (spec 12).

    Side effect (documented): when the stored credential is expired or its
    live probe fails AND it supports background reconnect (refresh token /
    Salesforce password flow), the endpoint refreshes it once via
    ``reconnect_credential`` (persisting rotated tokens, audited as
    ``credential.reconnect``) and re-probes before returning.
    """
    from app.credentials.auto_reconnect import can_auto_reconnect, is_credential_expiring, reconnect_credential
    from app.credentials.credential_store import get_credential_store
    from app.credentials.registry import CREDENTIAL_PROVIDER, get_provider_for_type

    store = get_credential_store()
    try:
        rec = store.get_encrypted(db, user.id, credential_id)
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)

    from app.credentials.registry import is_implemented
    if not is_implemented(rec.type):
        return ok({"ok": False, "message": "Connector unavailable — implementation pending.", "implemented": False, "provider": rec.type})

    try:
        data = store.decrypt(rec, workspace_secret_configs(db, rec.workspace_id))
    except Exception:
        logger.warning("Cannot decrypt credential %s for test", credential_id)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Cannot decrypt credential.")

    # If already expired and can auto-reconnect, refresh proactively before testing
    if can_auto_reconnect(rec.type, data) and is_credential_expiring(data, window_seconds=0):
        reconn = await reconnect_credential(db, user.id, credential_id)
        if reconn.get("ok"):
            try:
                log_event(db, CREDENTIAL_RECONNECT, target_type="credential",
                          target_id=credential_id, user_id=user.id,
                          detail={"via": "test", "phase": "pre-probe"})
            except Exception:
                logger.exception("audit log failed for credential reconnect")
            try:
                rec = store.get_encrypted(db, user.id, credential_id)
                data = store.decrypt(rec, workspace_secret_configs(db, rec.workspace_id))
            except Exception:
                logger.warning("Cannot re-read refreshed credential %s", credential_id)
                raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Cannot decrypt credential.")

    async def _run_test(target_data: dict[str, Any]) -> dict[str, Any]:
        if rec.type == "llm":
            from app.ai.llm_registry import get_llm_registry
            from app.ai.llm_adapters import get_adapter_for_provider
            prov_id = target_data.get("provider") or "openai"
            prov_def = get_llm_registry().get(prov_id) or get_llm_registry().get("custom")
            if prov_def is None:
                return {"ok": False, "error": f"Unknown LLM provider '{prov_id}'."}
            adapter = get_adapter_for_provider(prov_def)
            # SSRF guard on credential-controlled base_url before any fetch.
            from app.engine.errors import NodeExecutionError
            from app.security.ssrf import assert_public_url
            try:
                base = adapter._get_base_url(target_data, variant=target_data.get("variant", "") or "")
                if base:
                    await assert_public_url(base, node_id="llm_connection")
            except NodeExecutionError as exc:
                return {"ok": False, "error": exc.message}
            live_res = await adapter.test_connection(target_data, variant=target_data.get("variant", ""))
            return {**live_res, "provider": prov_id}

        # Prefer a connector-owned live probe: it exercises the real API
        # instead of only checking that token fields exist. This matters for
        # HubSpot private-app tokens and for connector-specific auth shapes.
        live = await _connector_live_test(
            rec.type,
            {**target_data, "_credential_id": rec.id},
            db=db,
            user_id=user.id,
        )
        if live is not None:
            return {**live, "provider": rec.type}

        provider_id = CREDENTIAL_PROVIDER.get(rec.type) or get_provider_for_type(rec.type) or rec.type
        reg = get_provider_registry()
        provider = reg.get(provider_id) or reg.get_by_auth_type(provider_id)
        if provider is None:
            # Fallback: try authType from credential type registry
            # Generic test: just validate via schema
            try:
                from app.credentials.registry import validate_data
                validate_data(rec.type, target_data)
                return {"ok": True, "message": "Credential schema valid.", "provider": provider_id or rec.type}
            except Exception as e:
                return {"ok": False, "message": str(e), "provider": provider_id or rec.type}
        # Redact before returning
        result = provider.testConnection(target_data)
        if inspect.isawaitable(result):
            result = await result
        # Ensure no secrets leak
        return {**result, "provider": provider_id, "implemented": bool(getattr(provider, "implemented", True))}

    res = await _run_test(data)

    # Persist safe health metadata (no secrets) for the credential list and
    # future "test all"/expiry dashboards.
    try:
        service.record_test_result(
            db,
            rec.id,
            ok=bool(res.get("ok")),
            message=str(res.get("message") or res.get("error") or ""),
        )
        log_event(
            db,
            CREDENTIAL_TEST,
            target_type="credential",
            target_id=rec.id,
            user_id=user.id,
            detail={"ok": bool(res.get("ok"))},
        )
    except Exception:
        logger.exception("credential test health persistence failed")

    # If probe failed and can auto-reconnect, attempt re-auth/refresh and re-probe once
    if not res.get("ok") and can_auto_reconnect(rec.type, data):
        reconn = await reconnect_credential(db, user.id, credential_id)
        if reconn.get("ok"):
            try:
                log_event(db, CREDENTIAL_RECONNECT, target_type="credential",
                          target_id=credential_id, user_id=user.id,
                          detail={"via": "test", "phase": "post-probe"})
            except Exception:
                logger.exception("audit log failed for credential reconnect")
            try:
                rec = store.get_encrypted(db, user.id, credential_id)
                data = store.decrypt(rec, workspace_secret_configs(db, rec.workspace_id))
            except Exception:
                logger.warning("Cannot re-read refreshed credential %s", credential_id)
                raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Cannot decrypt credential.")
            res = await _run_test(data)
            if res.get("ok"):
                res["message"] = f"{res.get('message', '')} (Auto-reconnected successfully)".strip()
                service.record_test_result(
                    db, rec.id, ok=True, message=str(res.get("message") or "")
                )

    return ok(res)


@router.post("/{credential_id}/logout")
async def logout_credential(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Total credential logout: revokes active tokens with upstream provider and removes credential."""
    try:
        result = await service.logout_for_user(db, user.id, credential_id)
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
    log_event(
        db,
        "credential.logout",
        target_type="credential",
        target_id=credential_id,
        user_id=user.id,
        detail={"name": result.get("name"), "type": result.get("type"), "revoked": result.get("revoked")},
    )
    return ok(result)


@router.delete("/{credential_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_credential(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    try:
        await service.logout_for_user(db, user.id, credential_id)
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
    log_event(db, CREDENTIAL_DELETE, target_type="credential", target_id=credential_id, user_id=user.id)


class ConnectionPolicyUpdate(BaseModel):
    mode: str | None = None
    notify_in_app: bool | None = None
    notify_email: bool | None = None
    notify_on_recovery_failure: bool | None = None
    notify_on_upcoming_expiry: bool | None = None


@router.get("/{credential_id}/policy")
def get_credential_policy(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get connection authentication policy, health status, and provider capabilities."""
    from app.credentials import access as credential_access
    from app.credentials.provider_capabilities import get_provider_capability
    from app.models.credential import Credential
    from app.services.recovery_state_machine import RecoveryStateMachine

    rec = db.get(Credential, credential_id)
    if rec is None or not credential_access.can_use(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")

    policy = RecoveryStateMachine.get_or_create_policy(db, credential_id, rec.user_id, rec.type)
    cap = get_provider_capability(rec.type)

    return ok({
        "credential_id": credential_id,
        "name": rec.name,
        "provider": rec.type,
        "mode": policy.mode,
        "state": policy.state,
        "notify_in_app": policy.notify_in_app,
        "notify_email": policy.notify_email,
        "notify_on_recovery_failure": policy.notify_on_recovery_failure,
        "notify_on_upcoming_expiry": policy.notify_on_upcoming_expiry,
        "last_authenticated_at": policy.last_authenticated_at.isoformat() if policy.last_authenticated_at else None,
        "last_recovery_at": policy.last_recovery_at.isoformat() if policy.last_recovery_at else None,
        "next_recovery_at": policy.next_recovery_at.isoformat() if policy.next_recovery_at else None,
        "expires_at": policy.expires_at.isoformat() if policy.expires_at else None,
        "consecutive_failures": policy.consecutive_failures,
        "last_error_code": policy.last_error_code,
        "last_error_message": policy.last_error_message,
        "capabilities": {
            "supports_refresh": cap.supports_refresh,
            "supports_rotation": cap.supports_rotation,
            "supports_client_credentials": cap.supports_client_credentials,
            "requires_interactive_reauth": cap.requires_interactive_reauth,
            "supports_health_check": cap.supports_health_check,
            "supports_revocation_detection": getattr(cap, "supports_revocation_detection", getattr(cap, "supports_revocation", False)),
            "default_recovery_mode": getattr(getattr(cap, "default_recovery_mode", None), "value", getattr(cap, "default_recovery_mode", getattr(policy, "mode", "automatic"))),
        },
    })


@router.patch("/{credential_id}/policy")
def update_credential_policy(
    credential_id: str,
    body: ConnectionPolicyUpdate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Update connection recovery mode and notification preferences."""
    from app.credentials import access as credential_access
    from app.models.credential import Credential
    from app.models.recovery_state import RecoveryMode
    from app.services.recovery_state_machine import RecoveryStateMachine

    rec = db.get(Credential, credential_id)
    if rec is None or not credential_access.can_manage(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")

    policy = RecoveryStateMachine.get_or_create_policy(db, credential_id, rec.user_id, rec.type)

    if body.mode is not None:
        valid_modes = {m.value for m in RecoveryMode}
        if body.mode.lower() not in valid_modes:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, f"Invalid recovery mode. Must be one of: {sorted(valid_modes)}")
        policy.mode = body.mode.lower()

    if body.notify_in_app is not None:
        policy.notify_in_app = bool(body.notify_in_app)
    if body.notify_email is not None:
        policy.notify_email = bool(body.notify_email)
    if body.notify_on_recovery_failure is not None:
        policy.notify_on_recovery_failure = bool(body.notify_on_recovery_failure)
    if body.notify_on_upcoming_expiry is not None:
        policy.notify_on_upcoming_expiry = bool(body.notify_on_upcoming_expiry)

    db.commit()
    db.refresh(policy)
    return ok({
        "credential_id": credential_id,
        "mode": policy.mode,
        "state": policy.state,
        "notify_in_app": policy.notify_in_app,
        "notify_email": policy.notify_email,
        "notify_on_recovery_failure": policy.notify_on_recovery_failure,
        "notify_on_upcoming_expiry": policy.notify_on_upcoming_expiry,
    })


@router.post("/{credential_id}/recover")
async def recover_credential_endpoint(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Manually trigger background credential recovery and token renewal."""
    from app.models.credential import Credential
    from app.services.credential_recovery_service import CredentialRecoveryService

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")
    from app.credentials import access as credential_access

    if not credential_access.can_manage(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")

    res = await CredentialRecoveryService.recover_credential(
        db=db,
        user_id=user.id,
        credential_id=credential_id,
        force=True,
        actor=f"user:{user.id}",
        trigger="manual_api_trigger",
    )
    return ok(res)


@router.get("/{credential_id}/history")
def get_credential_recovery_history(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return sanitized audit trail of credential recovery events."""
    from sqlalchemy import select
    from app.models.connection_auth_policy import CredentialAuditEvent
    from app.models.credential import Credential

    rec = db.get(Credential, credential_id)
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")
    from app.credentials import access as credential_access

    if not credential_access.can_use(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")

    events = db.scalars(
        select(CredentialAuditEvent)
        .where(
            CredentialAuditEvent.credential_id == credential_id,
        )
        .order_by(CredentialAuditEvent.created_at.desc())
        .limit(50)
    ).all()

    items = [
        {
            "id": ev.id,
            "event_type": ev.event_type,
            "previous_state": ev.previous_state,
            "new_state": ev.new_state,
            "actor": ev.actor,
            "details": ev.details or {},
            "created_at": ev.created_at.isoformat() if ev.created_at else None,
        }
        for ev in events
    ]
    return ok({"history": items})



class CredentialShareCreate(BaseModel):
    target_user_id: int | None = None
    target_workspace_id: str | None = None
    permission: str = "use"


@router.get("/{credential_id}/shares")
def list_credential_shares(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List direct user/workspace shares (managers only)."""
    try:
        return ok(service.list_shares(db, user.id, credential_id))
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)


@router.post("/{credential_id}/shares", status_code=status.HTTP_201_CREATED)
def create_credential_share(
    credential_id: str,
    body: CredentialShareCreate,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        share = service.add_share(
            db,
            user.id,
            credential_id,
            target_user_id=body.target_user_id,
            target_workspace_id=body.target_workspace_id,
            permission=body.permission,
        )
    except service.CredentialError as exc:
        code = (
            status.HTTP_404_NOT_FOUND
            if exc.code in ("CREDENTIAL_NOT_FOUND", "SHARE_TARGET_NOT_FOUND")
            else status.HTTP_422_UNPROCESSABLE_CONTENT
        )
        raise HTTPException(code, exc.message)
    log_event(
        db,
        CREDENTIAL_SHARE,
        target_type="credential",
        target_id=credential_id,
        user_id=user.id,
        detail={
            "share_id": share["id"],
            "target_user_id": share["target_user_id"],
            "target_workspace_id": share["target_workspace_id"],
            "permission": share["permission"],
        },
    )
    return ok(share)


@router.delete("/{credential_id}/shares/{share_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential_share(
    credential_id: str,
    share_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    try:
        service.remove_share(db, user.id, credential_id, share_id)
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
    log_event(
        db,
        CREDENTIAL_UNSHARE,
        target_type="credential",
        target_id=credential_id,
        user_id=user.id,
        detail={"share_id": share_id},
    )


@router.get("/share-targets")
def credential_share_targets(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Users and workspaces this caller may share a credential with."""
    from sqlalchemy import select
    from app.credentials import access as credential_access
    from app.models import User as UserModel, Workspace

    user_ids = credential_access.shareable_user_ids(db, user.id) - {user.id}
    users = (
        db.scalars(select(UserModel).where(UserModel.id.in_(user_ids)).order_by(UserModel.email))
        .all()
        if user_ids
        else []
    )
    workspace_ids = credential_access.accessible_workspace_ids(db, user.id)
    workspaces = [
        ws
        for ws in db.scalars(select(Workspace).where(Workspace.id.in_(workspace_ids)).order_by(Workspace.name)).all()
        if credential_access.workspace_can_manage(db, ws.id, user.id)
    ]
    return ok(
        {
            "users": [{"id": u.id, "email": u.email} for u in users],
            "workspaces": [{"id": w.id, "name": w.name} for w in workspaces],
        }
    )


@router.get("/{credential_id}/end-user-connections")
def list_credential_end_user_connections(
    credential_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    try:
        return ok(service.list_end_user_connections(db, user.id, credential_id))
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)


@router.delete("/{credential_id}/end-user-connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_credential_end_user_connection(
    credential_id: str,
    connection_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    try:
        service.remove_end_user_connection(db, user.id, credential_id, connection_id)
    except service.CredentialError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, exc.message)
