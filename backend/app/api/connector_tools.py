"""Connector operations as callable AI tools.

Every catalog connector operation is exposed with its declared JSON schema.
Read operations may run directly; write operations require ``confirm_write`` so
an agent cannot silently mutate a CRM. Credentials are resolved through the
same access rules as workflow execution.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.connectors import get_registry
from app.connectors.naming import is_hidden_in_catalog
from app.credentials import access
from app.credentials.service import CredentialError, resolve_credentials
from app.db import get_db
from app.models import Credential, GeneratedConnector, User

router = APIRouter(prefix="/api/connector-tools", tags=["connector-tools"])

_READ_PREFIXES = (
    "list",
    "get",
    "search",
    "query",
    "describe",
    "whoami",
    "read",
    "download",
    "preview",
)


def _risk(operation: str) -> str:
    return "read" if operation.lower().startswith(_READ_PREFIXES) else "write"


def _visible_definitions(db: Session, user: User) -> list:
    hidden_keys = {
        row.connector_key
        for row in db.query(GeneratedConnector).filter(GeneratedConnector.user_id != user.id).all()
    }
    return [
        definition
        for definition in get_registry().list_definitions()
        if definition.connector_key not in hidden_keys
        and not is_hidden_in_catalog(definition.connector_key)
    ]


def _credential_for(
    db: Session, user: User, definition: Any, credential_id: str | None
) -> Credential:
    rec = db.get(Credential, credential_id) if credential_id else None
    if rec is None:
        candidates = [
            row
            for row in access.list_accessible(db, user.id)
            if row.type in (definition.credential_types or {})
        ]
        rec = candidates[0] if candidates else None
    if rec is None or rec.type not in (definition.credential_types or {}):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No accessible credential for this connector.")
    if not access.can_use(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")
    return rec


@router.get("")
def list_connector_tools(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Tool definitions for the caller's accessible connector catalog."""
    tools: list[dict[str, Any]] = []
    for definition in _visible_definitions(db, user):
        for operation_key, operation in (definition.operations or {}).items():
            tools.append(
                {
                    "name": f"connector__{definition.connector_key}__{operation_key}",
                    "connector_key": definition.connector_key,
                    "operation": operation_key,
                    "display_name": f"{definition.display_name}: {operation.display_name}",
                    "description": operation.description,
                    "input_schema": operation.input_schema,
                    "credential_types": list((definition.credential_types or {}).keys()),
                    "risk": _risk(operation_key),
                    "retryable": bool(operation.retryable),
                }
            )
    return ok(tools)


class ConnectorToolExecute(BaseModel):
    connector_key: str = Field(min_length=1, max_length=128)
    operation: str = Field(min_length=1, max_length=128)
    params: dict[str, Any] = Field(default_factory=dict)
    credential_id: str | None = Field(default=None, max_length=64)
    confirm_write: bool = False


@router.post("/execute")
async def execute_connector_tool(
    body: ConnectorToolExecute,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    definition = get_registry().get_definition(body.connector_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    operation = (definition.operations or {}).get(body.operation)
    if operation is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Operation not found.")
    risk = _risk(body.operation)
    if risk == "write" and not body.confirm_write:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            detail={
                "code": "CONFIRM_WRITE_REQUIRED",
                "message": "This connector operation mutates remote data. Repeat with confirm_write=true after approval.",
            },
        )
    rec = _credential_for(db, user, definition, body.credential_id)
    try:
        resolved = resolve_credentials(db, user.id, {rec.type: rec.id})[rec.type]
    except CredentialError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.message)
    connector = get_registry().get(body.connector_key)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector runtime not found.")
    try:
        result = await connector.op_execute(
            body.operation,
            body.params,
            {"credentials": {rec.type: resolved}},
        )
    except Exception as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Connector tool failed: {exc}")
    log_event(
        db,
        "connector_tool.execute",
        target_type="connector",
        target_id=body.connector_key,
        user_id=user.id,
        detail={"operation": body.operation, "risk": risk, "credential_id": rec.id},
    )
    return ok({"result": result, "risk": risk, "operation": body.operation})
