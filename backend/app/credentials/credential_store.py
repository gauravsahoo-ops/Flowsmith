"""CredentialStore — secure storage abstraction."""
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List

from sqlalchemy.orm import Session

from app.models.credential import Credential
from app.security.crypto import decrypt_text, encrypt_text
from .schema_registry import get_schema_registry


class CredentialStore:
    """Wraps Credential persistence with encryption.

    Workflow JSON stores only credentialId + credentialType,
    never secrets. Secrets are encrypted at rest via Fernet.
    """

    def list_for_user(self, db: Session, user_id: int) -> List[Dict[str, str]]:
        from app.credentials import access
        recs = access.list_accessible(db, user_id)
        return [{"id": r.id, "name": r.name, "type": r.type} for r in recs]

    def create(self, db: Session, user_id: int, name: str, cred_type: str, data: Dict[str, Any]) -> Dict[str, str]:
        registry = get_schema_registry()
        normalized = registry.validate(cred_type, data)
        blob = encrypt_text(json.dumps(normalized, ensure_ascii=False))
        rec = Credential(id=f"cred_{uuid.uuid4().hex[:12]}", user_id=user_id, name=name, type=cred_type, data=blob)
        db.add(rec)
        db.commit()
        db.refresh(rec)
        return {"id": rec.id, "name": rec.name, "type": rec.type}

    def delete(self, db: Session, user_id: int, credential_id: str) -> None:
        from app.credentials import access
        from app.credentials.service import CredentialError
        rec = db.get(Credential, credential_id)
        if rec is None or not access.can_manage(db, user_id, rec):
            raise CredentialError("Credential not found.", code="CREDENTIAL_NOT_FOUND")
        db.delete(rec)
        db.commit()

    def get_encrypted(self, db: Session, user_id: int, credential_id: str) -> Credential:
        from app.credentials import access
        from app.credentials.service import CredentialError
        rec = db.get(Credential, credential_id)
        if rec is None or not access.can_use(db, user_id, rec):
            raise CredentialError(f"Credential '{credential_id}' not found.", code="CREDENTIAL_NOT_FOUND")
        return rec

    def decrypt(self, rec: Credential, workspace_configs=None) -> Dict[str, Any]:
        from app.credentials.external_secrets import resolve_refs
        raw = decrypt_text(rec.data)
        return resolve_refs(json.loads(raw), workspace_configs)


_credential_store = CredentialStore()


def get_credential_store() -> CredentialStore:
    return _credential_store
