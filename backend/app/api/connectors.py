"""Connector discovery endpoints (spec 37+).

Provides backend APIs for connector discovery as defined in the
Connector Framework v2 specification.

Required conceptual endpoints:

GET /api/connectors
GET /api/connectors/{connector_key}
GET /api/connectors/{connector_key}/operations
GET /api/connectors/{connector_key}/triggers
GET /api/connectors/{connector_key}/credential-types

Protect endpoints appropriately - read access for authenticated users,
writable operations require proper authorization.
"""

from __future__ import annotations

import ast
import logging

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import String, func, select
from sqlalchemy.orm import Session

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.config import get_settings
from app.db import get_db
from app.models import GeneratedConnector, User
from app.connectors.registry import ConnectorRegistry
from app.connectors import get_registry as _get_registry, ensure_builtin_connectors
from app.connectors.naming import is_hidden_in_catalog

router = APIRouter(prefix="/api/connectors", tags=["connectors"])
logger = logging.getLogger("connectors.api")


def get_registry() -> ConnectorRegistry:
    """FastAPI dependency: get the global connector registry."""
    ensure_builtin_connectors()
    return _get_registry()


def _hidden_connector_keys(db: Session, user: User) -> set[str]:
    """Generated connectors owned by another account."""
    return set(db.scalars(
        select(GeneratedConnector.connector_key).where(
            GeneratedConnector.user_id != user.id
        )
    ).all())


def _visible_definitions(
    registry: ConnectorRegistry,
    hidden: set[str],
    include_aliases: bool,
) -> list:
    return [
        d for d in registry.list_definitions()
        if not is_hidden_in_catalog(d.connector_key)
        and d.connector_key not in hidden
        and (
            include_aliases
            or d.metadata.get("implementation") not in ("native_alias", "native_trigger")
        )
    ]


def _implementation_counts(definitions: list) -> dict[str, int]:
    native = aliases = generated = catalog_only = 0
    for d in definitions:
        metadata = d.metadata or {}
        implementation = metadata.get("implementation")
        if implementation == "catalog_only":
            catalog_only += 1
        elif implementation in ("native_alias", "native_trigger"):
            aliases += 1
        elif metadata.get("source") == "openapi-import":
            generated += 1
        else:
            native += 1
    return {
        "total": len(definitions),
        "native": native,
        "nativeAliases": aliases,
        "generated": generated,
        "catalogOnly": catalog_only,
    }


@router.get("")
def list_connectors(
    include_aliases: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List the account's connectors (built-ins plus its generated ones).

    Compatibility aliases are hidden by default so the marketplace shows one
    card per canonical connector. Callers can opt into them explicitly.
    """
    registry = get_registry()
    definitions = _visible_definitions(
        registry, _hidden_connector_keys(db, user), include_aliases
    )
    from app.services.connector_releases import published_definition_map

    published = published_definition_map(db)
    effective = [published.get(d.connector_key, d) for d in definitions]
    certification_rows = {
        str(row.get("connector")): row
        for row in (_read_json_file("CONNECTOR_CERTIFICATION_V2.json").get("connectors") or [])
    }
    return ok(
        [
            {
                "connector_key": d.connector_key,
                "display_name": d.display_name,
                "description": d.description,
                "category": d.category,
                "connector_version": d.connector_version,
                "lifecycle_status": d.lifecycle_status,
                "icon": d.icon,
                "operations": list(d.operations.keys()),
                "triggers": list(d.triggers.keys()),
                "credential_types": list(d.credential_types.keys()),
                "metadata": d.metadata,
                "certification": certification_rows.get(d.connector_key) or {},
            }
            for d in effective
        ]
    )


@router.get("/options")
def connector_options(
    include_aliases: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Lightweight connector list for pickers and command-palette search."""
    definitions = _visible_definitions(
        get_registry(), _hidden_connector_keys(db, user), include_aliases
    )
    return ok(
        [
            {
                "connector_key": d.connector_key,
                "display_name": d.display_name,
                "category": d.category,
                "description": d.description,
            }
            for d in definitions
        ]
    )


@router.get("/stats")
def connector_stats(
    include_aliases: bool = False,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Counts by implementation without serializing every definition."""
    definitions = _visible_definitions(
        get_registry(), _hidden_connector_keys(db, user), include_aliases
    )
    return ok(_implementation_counts(definitions))


@router.get("/{connector_key}")
def get_connector(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get connector definition by key."""
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Connector '{connector_key}' not found.",
        )
    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Connector '{connector_key}' not found.",
        )
    from app.services.connector_releases import published_definition_map

    definition = published_definition_map(db, connector_key=connector_key).get(connector_key, definition)
    return ok(
        {
            "connector_key": definition.connector_key,
            "display_name": definition.display_name,
            "description": definition.description,
            "category": definition.category,
            "connector_version": definition.connector_version,
            "lifecycle_status": definition.lifecycle_status,
            "icon": definition.icon,
            "operations": {
                k: {
                    "operation_key": op.operation_key,
                    "operation_version": op.operation_version,
                    "display_name": op.display_name,
                    "description": op.description,
                    "credential_require": op.credential_require,
                    "retryable": op.retryable,
                    "idempotency": op.idempotency,
                }
                for k, op in definition.operations.items()
            },
            "triggers": {
                k: {
                    "trigger_key": t.trigger_key,
                    "trigger_version": t.trigger_version,
                    "trigger_type": t.trigger_type,
                    "configuration_schema": t.configuration_schema,
                    "credential_require": t.credential_require,
                }
                for k, t in definition.triggers.items()
            },
            "credential_types": {
                k: {
                    "type_key": ct.type_key,
                    "display_name": ct.display_name,
                    "description": ct.description,
                    "secret_fields": ct.secret_fields,
                    "validation_schema": ct.validation_schema,
                    "encryption_required": ct.encryption_required,
                }
                for k, ct in definition.credential_types.items()
            },
            "metadata": definition.metadata,
        }
    )


@router.get("/{connector_key}/operations")
def get_connector_operations(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get operation definitions for a connector."""
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Connector '{connector_key}' not found.")
    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Connector '{connector_key}' not found.",
        )
    from app.services.connector_releases import published_definition_map

    definition = published_definition_map(db, connector_key=connector_key).get(connector_key, definition)
    return ok(
        {
            "connector_key": connector_key,
            "operations": {
                op_key: {
                    "operation_key": op.operation_key,
                    "operation_version": op.operation_version,
                    "display_name": op.display_name,
                    "description": op.description,
                    "input_schema": op.input_schema,
                    "output_schema": op.output_schema,
                    "credential_require": op.credential_require,
                    "retryable": op.retryable,
                    "idempotency": op.idempotency,
                }
                for op_key, op in definition.operations.items()
            },
        }
    )


@router.get("/{connector_key}/triggers")
def get_connector_triggers(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get trigger definitions for a connector."""
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Connector '{connector_key}' not found.")
    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Connector '{connector_key}' not found.",
        )
    from app.services.connector_releases import published_definition_map

    definition = published_definition_map(db, connector_key=connector_key).get(connector_key, definition)
    return ok(
        {
            "connector_key": connector_key,
            "triggers": {
                trigger_key: {
                    "trigger_key": t.trigger_key,
                    "trigger_version": t.trigger_version,
                    "trigger_type": t.trigger_type,
                    "configuration_schema": t.configuration_schema,
                    "credential_require": t.credential_require,
                }
                for trigger_key, t in definition.triggers.items()
            },
        }
    )


@router.get("/{connector_key}/credential-types")
def get_connector_credential_types(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Get credential type definitions for a connector."""
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Connector '{connector_key}' not found.")
    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            f"Connector '{connector_key}' not found.",
        )
    from app.services.connector_releases import published_definition_map

    definition = published_definition_map(db, connector_key=connector_key).get(connector_key, definition)
    return ok(
        {
            "connector_key": connector_key,
            "credential_types": {
                ct_type: {
                    "type_key": ct.type_key,
                    "display_name": ct.display_name,
                    "description": ct.description,
                    "secret_fields": ct.secret_fields,
                    "validation_schema": ct.validation_schema,
                    "encryption_required": ct.encryption_required,
                }
                for ct_type, ct in definition.credential_types.items()
            },
        }
    )


async def _load_source_text(spec: Any) -> str | dict[str, Any]:
    """Fetch spec from HTTP/HTTPS URL (SSRF-safe, size-capped) or return raw text/dict."""
    if isinstance(spec, dict):
        return spec
    if isinstance(spec, str) and spec.strip().startswith(("http://", "https://")):
        from app.security.safe_http_client import get_safe_http_client

        async with get_safe_http_client() as client:
            resp = await client.get(
                spec.strip(),
                headers={"User-Agent": "Flowsmith-Connector-Importer/1.0"},
                timeout=30.0,
                max_response_bytes=5 * 1024 * 1024,
            )
        return resp.text
    return spec


class PreviewOpenApiRequest(BaseModel):
    spec: Any


class ImportOpenApiRequest(BaseModel):
    spec: Any
    name: str
    title: str = ""
    category: str = "api"
    base_url: str = ""


@router.post("/preview-openapi")
async def preview_openapi(
    body: PreviewOpenApiRequest,
    user: User = Depends(get_current_user),
) -> dict:
    """Preview an OpenAPI/Swagger spec before importing."""
    from app.connectors.openapi_import import parse_spec

    if not body.spec:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Spec URL, raw content, or schema object is required.")

    try:
        raw = await _load_source_text(body.spec)
    except Exception as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Failed to load spec: {exc}")

    try:
        api_spec = parse_spec(raw)
    except Exception as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Failed to parse OpenAPI spec: {exc}")

    return ok({
        "title": api_spec.title,
        "base_url": api_spec.base_url,
        "auth": {
            "kind": api_spec.auth.kind,
            "name": api_spec.auth.name,
        },
        "operations": [
            {
                "operation_key": op.operation_key,
                "method": op.method,
                "path": op.path,
                "summary": op.summary,
            }
            for op in api_spec.operations
        ],
        "operations_count": len(api_spec.operations),
    })


async def _import_openapi_impl(
    body: ImportOpenApiRequest,
    user: User,
    db: Session,
    *,
    force_key: str | None = None,
) -> dict:
    """Generate and register a private connector for the caller's account."""
    from pathlib import Path
    from app.connectors.openapi_import import parse_spec
    from app.connectors.openapi_emit import (
        connector_key_for,
        emit_connector_files,
        register_generated,
    )
    from app.connectors.ownership import resolve_user_connector_key

    name = body.name.strip()
    if not body.spec or not name:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Spec and connector name are required.")

    try:
        raw = await _load_source_text(body.spec)
    except Exception as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Failed to load spec: {exc}")

    try:
        api_spec = parse_spec(raw)
    except Exception as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Failed to parse OpenAPI spec: {exc}")

    if body.base_url.strip():
        api_spec.base_url = body.base_url.strip().rstrip("/")

    if not api_spec.base_url:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "No server URL declared in spec; please specify a Base URL override.",
        )

    if not api_spec.operations:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No operations found in OpenAPI spec.")

    manifest_key = connector_key_for(name)
    key = force_key or resolve_user_connector_key(db, user.id, manifest_key)
    owner = db.get(GeneratedConnector, key)
    if owner is not None and owner.user_id != user.id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Connector key belongs to another account.",
        )
    if owner is None:
        settings = get_settings()
        generated_count = db.scalar(
            select(func.count())
            .select_from(GeneratedConnector)
            .where(GeneratedConnector.user_id == user.id)
        ) or 0
        if generated_count >= settings.max_generated_connectors_per_user:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"Account generated-connector quota reached "
                f"({settings.max_generated_connectors_per_user}).",
            )
    display = body.title.strip() or api_spec.title or name
    files = emit_connector_files(key, display, api_spec, body.category or "api")

    for filename, source in files.items():
        try:
            tree = ast.parse(source, filename=f"<gen_{key}>")
        except SyntaxError as exc:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Generated code syntax error: {exc}")
        # Generated modules must be exactly: module docstring, then
        # `from __future__ import annotations`. Anything between them means a
        # user-controlled docstring breakout tried to inject statements
        # (defense-in-depth against RCE via info.title / servers.url).
        nodes = tree.body
        if (
            nodes
            and isinstance(nodes[0], ast.Expr)
            and isinstance(nodes[0].value, ast.Constant)
            and isinstance(nodes[0].value.value, str)
        ):
            nodes = nodes[1:]
        if not (nodes and isinstance(nodes[0], ast.ImportFrom) and nodes[0].module == "__future__"):
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                f"Generated code rejected: unexpected statements before the future import in {filename}",
            )

    gen_dir = Path(__file__).resolve().parent.parent / "connectors" / "generated"
    gen_dir.mkdir(parents=True, exist_ok=True)

    for filename, source in files.items():
        (gen_dir / filename).write_text(source, encoding="utf-8")

    registry = get_registry()
    count = register_generated(registry, str(gen_dir))

    owner = db.get(GeneratedConnector, key)
    if owner is None:
        db.add(GeneratedConnector(
            connector_key=key,
            user_id=user.id,
            source="import",
        ))
    else:
        owner.user_id = user.id
        owner.source = "import"
    db.commit()
    log_event(
        db,
        "connector.imported",
        target_type="connector",
        target_id=key,
        user_id=user.id,
        detail={"manifest_key": manifest_key, "operations_count": len(api_spec.operations)},
    )

    return ok({
        "success": True,
        "connector_key": key,
        "manifest_key": manifest_key,
        "display_name": display,
        "operations_count": len(api_spec.operations),
        "auth_kind": api_spec.auth.kind,
        "registered_count": count,
    })


@router.post("/import-openapi")
async def import_openapi(
    body: ImportOpenApiRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Generate and register a private connector for the caller's account."""
    return await _import_openapi_impl(body, user, db)


class ConnectorDiagnoseBody(BaseModel):
    credentials: dict[str, Any] | None = None


@router.get("/diagnostics/summary")
def get_connector_certification_summary(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return a diagnostic audit of the caller's connector catalog."""
    from app.connectors.diagnostic_engine import list_all_certification_tiers
    return ok(list_all_certification_tiers(_hidden_connector_keys(db, user)))


@router.get("/{connector_key}/diagnose")
@router.post("/{connector_key}/diagnose")
async def diagnose_connector_endpoint(
    connector_key: str,
    body: ConnectorDiagnoseBody | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Perform a comprehensive diagnostic inspection and live probe on a connector."""
    if connector_key in _hidden_connector_keys(db, user):
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Connector '{connector_key}' not found.")
    from app.connectors.diagnostic_engine import diagnose_connector
    creds = body.credentials if body else None
    result = await diagnose_connector(connector_key, credentials=creds)
    if not result.get("ok"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, result.get("error", "Connector not found"))
    return ok(result)


def _read_json_file(relative: str) -> dict:
    import json
    from pathlib import Path

    root = Path(__file__).resolve().parents[3]
    path = root / "docs" / "integration-platform" / relative
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _connector_certification_row(connector_key: str) -> dict | None:
    data = _read_json_file("CONNECTOR_CERTIFICATION_V2.json")
    for row in data.get("connectors") or []:
        if str(row.get("connector")) == connector_key:
            return row
    return None


def _connector_live_evidence(connector_key: str) -> dict | None:
    data = _read_json_file("LIVE_CERTIFICATION_EVIDENCE.json")
    for row in data.get("evidence") or []:
        if str(row.get("connector")) == connector_key:
            return row
    return None


@router.get("/{connector_key}/trust")
def get_connector_trust(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Per-connector trust card: certification, live evidence, scopes, limits.

    This is a factual surface. It never upgrades a connector: a missing or
    stale live probe remains visibly unverified.
    """
    from app.connectors import get_registry
    from app.credentials.registry import list_types

    registry = get_registry()
    definition = registry.get_definition(connector_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    from app.services.connector_releases import published_definition_map

    definition = published_definition_map(db, connector_key=connector_key).get(connector_key, definition)
    instance = registry.get(connector_key)
    credential_types = []
    type_catalog = {entry["type"]: entry for entry in list_types()}
    for key, ct in (definition.credential_types or {}).items():
        catalog = type_catalog.get(key) or {}
        credential_types.append(
            {
                "type": key,
                "display_name": getattr(ct, "display_name", key),
                "required": (getattr(ct, "validation_schema", {}) or {}).get("required") or [],
                "secret_fields": list(getattr(ct, "secret_fields", []) or []),
                "auth_method": catalog.get("auth_method"),
                "ui": catalog.get("ui") or {},
            }
        )
    cert = _connector_certification_row(connector_key) or {}
    evidence = _connector_live_evidence(connector_key) or {}
    return ok(
        {
            "connector": connector_key,
            "display_name": definition.display_name,
            "description": definition.description,
            "category": definition.category,
            "version": definition.connector_version,
            "lifecycle": definition.lifecycle_status,
            "operations": len(definition.operations or {}),
            "triggers": len(definition.triggers or {}),
            "credential_types": credential_types,
            "probe_supported": callable(getattr(instance, "test_connection", None)),
            "certification": {
                "state": cert.get("certification") or "STATIC_VALIDATED",
                "availability": cert.get("availability") or "LIVE_TEST_UNAVAILABLE",
                "evidence_timestamp": cert.get("evidence_timestamp"),
                "expires_at": cert.get("expires_at"),
                "is_stale": bool(cert.get("is_stale")),
                "is_expired": bool(cert.get("is_expired")),
                "authentication": cert.get("authentication") or {},
                "operations": cert.get("operations") or {},
            },
            "live_evidence": {
                "status": evidence.get("status") or evidence.get("result"),
                "checked_at": evidence.get("checked_at") or evidence.get("validated_at") or evidence.get("timestamp"),
                "message": evidence.get("message") or evidence.get("reason") or evidence.get("error"),
                "environment": evidence.get("environment"),
            }
            if evidence
            else None,
            "claim": "No production certification is implied. Live evidence is required before any live claim.",
        }
    )


@router.get("/{connector_key}/options/{field}")
async def connector_field_options(
    connector_key: str,
    field: str,
    credential_id: str | None = Query(default=None, max_length=64),
    depends: str = Query(default="{}", max_length=4000),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Provider-backed values for one parameter field."""
    import json

    from app.connectors import get_registry
    from app.connectors.option_sources import load_options, source_for
    from app.credentials import access as credential_access
    from app.credentials.service import CredentialError, resolve_credentials
    from app.models import Credential

    trigger_aliases = {
        "google_sheets_trigger": "google_sheets",
        "salesforce_poll_trigger": "salesforce",
        "hubspot_trigger": "hubspot",
    }
    connector_key = trigger_aliases.get(connector_key, connector_key)
    definition = get_registry().get_definition(connector_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    source = source_for(connector_key, field)
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No dynamic option source for this field.")
    try:
        dependency_values = json.loads(depends or "{}")
        if not isinstance(dependency_values, dict):
            dependency_values = {}
    except ValueError:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "depends must be a JSON object.")

    rec = db.get(Credential, credential_id) if credential_id else None
    if rec is None:
        candidates = [
            r
            for r in credential_access.list_accessible(db, user.id)
            if r.type in (definition.credential_types or {})
        ]
        rec = candidates[0] if candidates else None
    if rec is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No accessible credential for this connector.")
    if rec.type not in (definition.credential_types or {}):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Credential type does not match connector.")
    if not credential_access.can_use(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Credential not found.")

    connector = get_registry().get(connector_key)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector runtime not found.")

    try:
        creds = resolve_credentials(db, user.id, {rec.type: rec.id})[rec.type]
        # Release the request session before awaiting provider I/O; a slow
        # provider must not hold a pooled DB connection or row lock.
        db.close()
        options = await load_options(
            connector_key=connector_key,
            field=field,
            connector=connector,
            credentials=creds,
            depends=dependency_values,
        )
    except CredentialError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.message)
    except Exception as exc:
        logger.warning("option load failed for %s.%s: %s", connector_key, field, exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Could not load options from the provider.")
    return ok({"options": options, "source": source})


def _normalize_field_rows(connector_key: str, payload: dict) -> list[dict]:
    rows: list[dict] = []
    # Connector operation envelopes wrap their metadata under "output".
    if isinstance(payload, dict) and isinstance(payload.get("output"), dict):
        payload = payload["output"]

    def collect(items):
        for item in items or []:
            if not isinstance(item, dict):
                continue
            name = item.get("name") or item.get("logical_name")
            if not name:
                continue
            options = []
            for pick in (
                item.get("picklistValues")
                or item.get("picklist_values")
                or item.get("options")
                or []
            ):
                if isinstance(pick, dict):
                    options.append({"label": pick.get("label") or pick.get("value"), "value": pick.get("value")})
                else:
                    options.append({"label": str(pick), "value": pick})
            rows.append(
                {
                    "name": name,
                    "label": item.get("label") or item.get("display_name") or name,
                    "type": item.get("type") or item.get("fieldType") or item.get("attribute_type") or "string",
                    "required": bool(item.get("required") or item.get("createable") is False),
                    "updateable": item.get("updateable", True),
                    "createable": item.get("createable", True),
                    "description": item.get("description") or item.get("help_text") or "",
                    "options": options,
                }
            )

    if connector_key == "hubspot":
        collect(payload.get("properties") or (payload.get("data") or {}).get("results"))
    elif connector_key == "salesforce":
        collect(payload.get("fields") or (payload.get("data") or {}).get("fields"))
    elif connector_key == "dynamics_crm":
        collect(payload.get("fields") or payload.get("attributes"))
    elif connector_key == "mailchimp":
        raw = payload.get("merge_fields") or (payload.get("data") or {}).get("merge_fields") or []
        for item in raw:
            if not isinstance(item, dict):
                continue
            tag = item.get("tag")
            if not tag:
                continue
            raw_options = item.get("options")
            options = []
            if isinstance(raw_options, list):
                for pick in raw_options:
                    if isinstance(pick, dict):
                        value = pick.get("value")
                        if value is not None and str(value).strip() != "":
                            options.append({"label": pick.get("label") or value, "value": value})
                    elif str(pick).strip():
                        options.append({"label": str(pick), "value": str(pick)})
            description = str(item.get("help_text") or item.get("helptext") or "").strip()
            if not description and isinstance(raw_options, dict):
                date_format = str(raw_options.get("date_format") or "").strip()
                if date_format:
                    description = f"Date format: {date_format}"
            rows.append(
                {
                    "name": str(tag),
                    "label": item.get("name") or str(tag),
                    "type": item.get("type") or "text",
                    "required": bool(item.get("required")),
                    "updateable": True,
                    "createable": True,
                    "description": description,
                    "options": options,
                }
            )
    elif connector_key in ("postgres", "mysql", "mssql"):
        raw = payload.get("columns") or (payload.get("data") or {}).get("columns") or []
        for item in raw:
            if not isinstance(item, dict):
                continue
            name = item.get("column_name") or item.get("name")
            if not name:
                continue
            rows.append(
                {
                    "name": name,
                    "label": item.get("label") or name,
                    "type": item.get("data_type") or item.get("type") or "string",
                    "required": bool(item.get("required") or item.get("is_nullable") == "NO"),
                    "updateable": True,
                    "createable": True,
                    "description": item.get("description") or "",
                    "options": [],
                }
            )
    return rows


@router.get("/{connector_key}/objects/{object_name}/fields")
async def get_connector_object_fields(
    connector_key: str,
    object_name: str,
    credential_id: str | None = Query(default=None, max_length=64),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Field schema for the revenue field mapper (HubSpot/Salesforce/Dynamics)."""
    from app.connectors import get_registry
    from app.credentials import access as credential_access
    from app.credentials.service import CredentialError, resolve_credentials
    from app.models import Credential

    if connector_key not in ("hubspot", "salesforce", "dynamics_crm", "postgres", "mysql", "mssql", "mailchimp"):
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Field mapping is supported for CRM, relational, and Mailchimp audience connectors.",
        )
    definition = get_registry().get_definition(connector_key)
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    rec = db.get(Credential, credential_id) if credential_id else None
    if rec is None:
        candidates = [
            r for r in credential_access.list_accessible(db, user.id)
            if r.type in (definition.credential_types or {})
        ]
        rec = candidates[0] if candidates else None
    if rec is None or not credential_access.can_use(db, user.id, rec):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No accessible credential for this connector.")
    connector = get_registry().get(connector_key)
    if connector is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector runtime not found.")

    try:
        creds = resolve_credentials(db, user.id, {rec.type: rec.id})[rec.type]
        # Release the request session before awaiting provider I/O; a slow
        # provider must not hold a pooled DB connection or row lock.
        db.close()
        if connector_key == "hubspot":
            result = await connector.op_execute(
                "get_properties",
                {"object_type": object_name},
                {"credentials": {connector_key: creds}},
            )
        elif connector_key == "salesforce":
            result = await connector.op_execute(
                "describe",
                {"object_name": object_name},
                {"credentials": {connector_key: creds}},
            )
        elif connector_key in ("postgres", "mysql"):
            result = await connector.op_execute(
                "describe_table",
                {"table": object_name},
                {"credentials": {connector_key: creds}},
            )
        elif connector_key == "dynamics_crm":
            result = await connector.op_execute(
                "describe_entity",
                {"entity": object_name},
                {"credentials": {connector_key: creds}},
            )
        elif connector_key == "mssql":
            result = await connector.op_execute(
                "describe",
                {"table": object_name},
                {"credentials": {connector_key: creds}},
            )
        elif connector_key == "mailchimp":
            result = await connector.list_merge_fields(
                object_name,
                {"credentials": {connector_key: creds}},
            )
        else:
            raise HTTPException(
                status.HTTP_400_BAD_REQUEST,
                "Field mapping is supported for CRM, relational, and Mailchimp audience connectors.",
            )
    except CredentialError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, exc.message)
    except Exception as exc:
        logger.warning("field schema load failed for %s/%s: %s", connector_key, object_name, exc)
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Could not load the object schema from the provider.")
    return ok({
        "connector": connector_key,
        "object": object_name,
        "fields": _normalize_field_rows(connector_key, result),
        "source": "provider",
    })


@router.get("/{connector_key}/versions")
def get_connector_versions(
    connector_key: str,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Release catalog, persistent version artifacts, and current executability."""
    from app.connectors import get_registry
    from app.models import ConnectorVersionArtifact
    from app.services.connector_releases import list_releases, release_to_dict

    registry = get_registry()
    active = registry.get_definition(connector_key)
    if active is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Connector not found.")
    release_rows = list_releases(db, connector_key)
    effective_active = release_rows[0].version if release_rows else active.connector_version
    # Avoid loading full definition/source blobs just to report artifact flags.
    artifact_rows = db.execute(
        select(
            ConnectorVersionArtifact.version,
            ConnectorVersionArtifact.implementation,
            ConnectorVersionArtifact.created_at,
            func.coalesce(
                func.length(func.cast(ConnectorVersionArtifact.source_json, String)) > 4,
                False,
            ).label("has_source"),
        )
        .where(ConnectorVersionArtifact.connector_key == connector_key)
        .order_by(ConnectorVersionArtifact.created_at.desc())
    ).all()
    return ok({
        "connector": connector_key,
        "active": effective_active,
        "code_version": active.connector_version,
        "releases": [release_to_dict(row) for row in release_rows],
        "versions": [
            {
                "version": row.version,
                "implementation": row.implementation,
                "has_source": bool(row.has_source),
                "executable": registry.get_versioned(connector_key, row.version) is not None,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            }
            for row in artifact_rows
        ],
    })
