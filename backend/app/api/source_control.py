"""Git source control for workspace workflows.

Exports sanitized workflow JSON to a Git repository and imports it back as new
inactive versions. Credentials and secrets are never exported.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import tempfile
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.access import workspace_can_edit
from app.api.auth import get_current_user
from app.api.common import ok, validate_workflow_payload
from app.db import get_db
from app.importexport import sanitize_workflow_data
from app.models import SourceControlConfig, User, WorkflowRecord, WorkflowVersionRecord
from app.security.crypto import decrypt_text, encrypt_text

router = APIRouter(prefix="/api/source-control", tags=["source-control"])
logger = logging.getLogger("source_control")

_SAFE_DIR = re.compile(r"^[A-Za-z0-9_./-]+$")


class SourceControlPayload(BaseModel):
    workspace_id: str = Field(min_length=1, max_length=64)
    repo_url: str = Field(min_length=1, max_length=2048)
    branch: str = Field(default="main", max_length=255)
    directory: str = Field(default="flowsmith/workflows", max_length=512)
    token: str | None = Field(default=None, max_length=4096)


def _require_workspace(db: Session, user: User, workspace_id: str) -> None:
    if not workspace_can_edit(db, workspace_id, user.id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Workspace not found.")


def _validate(payload: SourceControlPayload) -> None:
    from app.config import get_settings

    parsed = urlparse(payload.repo_url)
    local_path = Path(payload.repo_url).expanduser()
    allowed_local = local_path.is_dir() and get_settings().app_env != "production"
    if not allowed_local:
        if parsed.scheme != "https" or not parsed.netloc:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Repository URL must be HTTPS (or an existing local path in development).",
            )
    directory = (payload.directory or "").replace("\\", "/").strip("/")
    if not directory or ".." in directory or not _SAFE_DIR.fullmatch(directory):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Invalid repository directory.")


def _auth_url(repo_url: str, token: str | None) -> str:
    if not token:
        return repo_url
    if repo_url.startswith("https://"):
        return repo_url.replace("https://", f"https://x-access-token:{quote(token)}@", 1)
    return repo_url


def _repo_for(config: SourceControlConfig, token: str | None) -> tuple[Any, str]:
    from git import Repo

    tmp = tempfile.mkdtemp(prefix="flowsmith-source-")
    url = _auth_url(config.repo_url, token)
    try:
        repo = Repo.clone_from(url, tmp, branch=config.branch, depth=1)
    except Exception:
        repo = Repo.clone_from(url, tmp)
        try:
            repo.git.checkout("-B", config.branch)
        except Exception:
            pass
    return repo, tmp


def _token_of(config: SourceControlConfig) -> str | None:
    if not config.token_encrypted:
        return None
    try:
        return decrypt_text(config.token_encrypted)
    except Exception:
        return None


@router.get("/config")
def get_source_control_config(
    workspace_id: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_workspace(db, user, workspace_id)
    config = db.scalar(
        select(SourceControlConfig).where(SourceControlConfig.workspace_id == workspace_id)
    )
    if config is None:
        return ok({"configured": False, "workspace_id": workspace_id})
    return ok(
        {
            "configured": True,
            "workspace_id": workspace_id,
            "repo_url": config.repo_url,
            "branch": config.branch,
            "directory": config.directory,
            "has_token": bool(config.token_encrypted),
        }
    )


@router.put("/config")
def save_source_control_config(
    body: SourceControlPayload,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_workspace(db, user, body.workspace_id)
    _validate(body)
    config = db.scalar(
        select(SourceControlConfig).where(SourceControlConfig.workspace_id == body.workspace_id)
    )
    if config is None:
        config = SourceControlConfig(
            id=f"sc_{uuid.uuid4().hex[:12]}",
            workspace_id=body.workspace_id,
            repo_url=body.repo_url,
            branch=body.branch or "main",
            directory=body.directory,
            token_encrypted=encrypt_text(body.token).decode("utf-8") if body.token else None,
            updated_by=user.id,
        )
        db.add(config)
    else:
        config.repo_url = body.repo_url
        config.branch = body.branch or "main"
        config.directory = body.directory
        if body.token:
            config.token_encrypted = encrypt_text(body.token).decode("utf-8")
        config.updated_by = user.id
    db.commit()
    return ok({"configured": True, "workspace_id": body.workspace_id})


@router.post("/export")
def export_workflows(
    body: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace_id = str(body.get("workspace_id") or "")
    _require_workspace(db, user, workspace_id)
    config = db.scalar(
        select(SourceControlConfig).where(SourceControlConfig.workspace_id == workspace_id)
    )
    if config is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source control is not configured.")
    workflows = db.scalars(
        select(WorkflowRecord).where(
            WorkflowRecord.workspace_id == workspace_id,
            WorkflowRecord.deleted_at.is_(None),
        )
    ).all()
    token = _token_of(config)
    repo, tmp = _repo_for(config, token)
    try:
        target = Path(tmp) / config.directory
        target.mkdir(parents=True, exist_ok=True)
        written = 0
        for rec in workflows:
            safe = sanitize_workflow_data(rec.data or {})
            payload = {
                "id": rec.id,
                "name": rec.name,
                "description": rec.description,
                "source_version": rec.version,
                "data": safe,
            }
            (target / f"{rec.id}.json").write_text(
                json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
            )
            written += 1
        rel = str(target.relative_to(tmp)).replace("\\", "/")
        repo.git.add(rel)
        committed = False
        if repo.is_dirty(untracked_files=True):
            repo.index.commit(f"flowsmith: export {written} workflows")
            committed = True
            if repo.remotes:
                repo.remote().push(config.branch)
        return ok(
            {
                "exported": written,
                "committed": committed,
                "branch": config.branch,
                "directory": config.directory,
            }
        )
    except Exception as exc:
        logger.warning("source-control export failed: %s", exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Git export failed.") from exc
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


@router.post("/import")
def import_workflows(
    body: dict,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    workspace_id = str(body.get("workspace_id") or "")
    _require_workspace(db, user, workspace_id)
    config = db.scalar(
        select(SourceControlConfig).where(SourceControlConfig.workspace_id == workspace_id)
    )
    if config is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Source control is not configured.")
    token = _token_of(config)
    repo, tmp = _repo_for(config, token)
    imported: list[str] = []
    try:
        target = Path(tmp) / config.directory
        if not target.is_dir():
            return ok({"imported": [], "count": 0})
        for path in sorted(target.glob("*.json")):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                data = payload.get("data") if isinstance(payload, dict) else None
                if not isinstance(data, dict):
                    continue
                workflow = validate_workflow_payload(
                    data, db=db, workspace_id=workspace_id, user_id=user.id
                )
                requested_id = str(workflow.id or "").strip()
                existing = db.get(WorkflowRecord, requested_id) if requested_id else None
                new_id = requested_id if requested_id and existing is None else f"wf_{uuid.uuid4().hex[:12]}"
                name = workflow.name
                if existing is not None:
                    name = f"{name} (imported)"
                dumped = workflow.model_dump(mode="json")
                rec = WorkflowRecord(
                    id=new_id,
                    user_id=user.id,
                    workspace_id=workspace_id,
                    name=name[:255],
                    description=str(payload.get("description") or "")[:2000],
                    version=1,
                    data=dumped,
                    active=False,
                )
                db.add(rec)
                db.flush()
                try:
                    from app.services.connector_installations import sync_workflow_dependencies

                    sync_workflow_dependencies(db, new_id, dumped, workspace_id)
                except Exception:
                    logger.exception("dependency indexing skipped for %s", new_id)
                db.add(
                    WorkflowVersionRecord(
                        id=f"ver_{uuid.uuid4().hex[:12]}",
                        workflow_id=new_id,
                        version=1,
                        data=dumped,
                        user_id=user.id,
                        is_active=True,
                    )
                )
                imported.append(new_id)
            except Exception:
                logger.exception("source-control import skipped %s", path.name)
                continue
        db.commit()
        return ok({"imported": imported, "count": len(imported)})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
