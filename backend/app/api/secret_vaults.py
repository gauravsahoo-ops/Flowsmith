"""Workspace-scoped external secret vault configuration."""

from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import workspace_can_edit
from app.api.auth import get_current_user
from app.api.common import ok
from app.db import get_db
from app.models import SecretVaultConfig, User
from app.security.crypto import decrypt_text, encrypt_text

router = APIRouter(prefix="/api/secret-vaults", tags=["secret-vaults"])

PROVIDERS = {"vault", "aws", "azure", "gcp", "1password", "infisical"}


class VaultPayload(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=64)
    provider: str = Field(min_length=1, max_length=32)
    config: dict[str, Any]


def _require(db: Session, user: User, workspace_id: str) -> None:
    if not workspace_can_edit(db, workspace_id, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found.")


@router.get("")
def list_secret_vaults(
    workspace_id: str = Query(min_length=1, max_length=64),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require(db, user, workspace_id)
    rows = db.scalars(
        select(SecretVaultConfig).where(SecretVaultConfig.workspace_id == workspace_id)
    ).all()
    items = []
    for row in rows:
        try:
            config = json.loads(decrypt_text(row.config_encrypted))
        except Exception:
            config = {}
        items.append(
            {
                "provider": row.provider,
                "configured": True,
                "fields": sorted(config.keys()) if isinstance(config, dict) else [],
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            }
        )
    return ok(items)


@router.put("")
def save_secret_vault(
    body: VaultPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require(db, user, body.workspace_id)
    if body.provider not in PROVIDERS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unsupported secret provider.")
    if not body.config:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Vault configuration is required.")
    row = db.scalar(
        select(SecretVaultConfig).where(
            SecretVaultConfig.workspace_id == body.workspace_id,
            SecretVaultConfig.provider == body.provider,
        )
    )
    blob = encrypt_text(json.dumps(body.config, ensure_ascii=False)).decode("utf-8")
    if row is None:
        row = SecretVaultConfig(
            id=f"sv_{uuid.uuid4().hex[:12]}",
            workspace_id=body.workspace_id,
            provider=body.provider,
            config_encrypted=blob,
            created_by=user.id,
        )
        db.add(row)
    else:
        row.config_encrypted = blob
    db.commit()
    return ok({"provider": body.provider, "configured": True})


@router.delete("/{provider}", status_code=status.HTTP_204_NO_CONTENT)
def delete_secret_vault(
    provider: str,
    workspace_id: str = Query(min_length=1, max_length=64),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    _require(db, user, workspace_id)
    row = db.scalar(
        select(SecretVaultConfig).where(
            SecretVaultConfig.workspace_id == workspace_id,
            SecretVaultConfig.provider == provider,
        )
    )
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Vault not found.")
    db.delete(row)
    db.commit()
