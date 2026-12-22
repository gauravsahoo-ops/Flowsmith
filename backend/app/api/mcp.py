"""MCP (Model Context Protocol) server for AI agent integration.

Exposes workflow operations as MCP tools so AI agents can
discover, trigger, and monitor automations.
"""

from __future__ import annotations

import json
import logging
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.api.auth import get_current_user
from app.api.common import ok
from app.audit import log_event
from app.db import get_db
from app.models import Execution, User, WorkflowRecord
from app.api.access import (
    PERMISSION_VIEW,
    accessible_ids,
    get_permission,
)
from app.services.user_export import create_user_export, list_user_exports

logger = logging.getLogger(__name__)

router = APIRouter()


class MCPToolCall(BaseModel):
    name: str
    arguments: dict[str, Any] = {}


class MCPTool(BaseModel):
    name: str
    description: str
    input_schema: dict[str, Any]


# --- MCP Tool Definitions ---

MCP_TOOLS: list[MCPTool] = [
    MCPTool(
        name="list_workflows",
        description="List all available workflows in the workspace",
        input_schema={
            "type": "object",
            "properties": {
                "workspace_id": {"type": "string", "description": "Workspace ID to filter by"},
            },
        },
    ),
    MCPTool(
        name="get_workflow",
        description="Get details of a specific workflow",
        input_schema={
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string", "description": "Workflow ID"},
            },
            "required": ["workflow_id"],
        },
    ),
    MCPTool(
        name="trigger_workflow",
        description="Trigger a workflow execution",
        input_schema={
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string", "description": "Workflow ID to trigger"},
                "input_data": {"type": "object", "description": "Input data for the trigger"},
            },
            "required": ["workflow_id"],
        },
    ),
    MCPTool(
        name="get_execution",
        description="Get status and result of a specific execution",
        input_schema={
            "type": "object",
            "properties": {
                "execution_id": {"type": "string", "description": "Execution ID"},
            },
            "required": ["execution_id"],
        },
    ),
    MCPTool(
        name="list_executions",
        description="List recent executions for a workflow",
        input_schema={
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string", "description": "Workflow ID to filter by"},
                "status": {"type": "string", "description": "Filter by status (running, completed, failed)"},
                "limit": {"type": "integer", "description": "Max results (default 10)"},
            },
        },
    ),
    MCPTool(
        name="create_backup",
        description="Create a private export of your account data",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Optional backup name"},
            },
        },
    ),
    MCPTool(
        name="list_backups",
        description="List your private account exports",
        input_schema={"type": "object", "properties": {}},
    ),
    MCPTool(
        name="set_workflow_active",
        description="Arm (activate) or disarm a workflow's triggers",
        input_schema={
            "type": "object",
            "properties": {
                "workflow_id": {"type": "string", "description": "Workflow ID"},
                "active": {"type": "boolean", "description": "true to arm, false to disarm"},
            },
            "required": ["workflow_id", "active"],
        },
    ),
    MCPTool(
        name="use_template",
        description="Create a new workflow from a template in the library",
        input_schema={
            "type": "object",
            "properties": {
                "template_id": {"type": "integer", "description": "Template ID"},
                "new_id": {"type": "string", "description": "Optional id for the new workflow"},
            },
            "required": ["template_id"],
        },
    ),
    MCPTool(
        name="list_connectors",
        description="List all available integration connectors, their categories, and operations",
        input_schema={
            "type": "object",
            "properties": {
                "category": {"type": "string", "description": "Optional category filter"},
            },
        },
    ),
    MCPTool(
        name="search_knowledge",
        description="Perform semantic search over workspace RAG vector knowledge base",
        input_schema={
            "type": "object",
            "properties": {
                "collection_id": {"type": "string", "description": "Collection ID"},
                "query": {"type": "string", "description": "Search query"},
                "top_k": {"type": "integer", "description": "Number of matches (default 4)"},
            },
            "required": ["collection_id", "query"],
        },
    ),
    MCPTool(
        name="query_data_table",
        description="Query and filter rows from a workspace Data Table",
        input_schema={
            "type": "object",
            "properties": {
                "table_id": {"type": "string", "description": "Data Table ID"},
                "limit": {"type": "integer", "description": "Max rows to return (default 20)"},
            },
            "required": ["table_id"],
        },
    ),
]


# --- MCP Resources & Prompts (Phase 42-lite) ---

@router.get("/api/mcp/resources")
def list_mcp_resources(user: User = Depends(get_current_user), db=Depends(get_db)) -> dict:
    """Workflows exposed as MCP resources (uri: workflow://{id})."""
    from sqlalchemy import select

    ids = accessible_ids(db, user)
    if not ids:
        return ok([])
    stmt = (
        select(WorkflowRecord)
        .where(WorkflowRecord.id.in_(ids), WorkflowRecord.deleted_at.is_(None))
        .order_by(WorkflowRecord.updated_at.desc())
        .limit(50)
    )
    wfs = db.execute(stmt).scalars().all()
    return ok([{
        "uri": f"workflow://{w.id}",
        "name": w.name,
        "description": w.description or "",
        "mimeType": "application/json",
    } for w in wfs])


@router.get("/api/mcp/resources/workflow/{workflow_id}")
def read_mcp_resource(workflow_id: str, user: User = Depends(get_current_user), db=Depends(get_db)) -> dict:
    perm = get_permission(db, workflow_id, user)
    if perm is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Resource not found.")
    wf = db.get(WorkflowRecord, workflow_id)
    from app.engine.redact import redact_sensitive

    return ok({
        "uri": f"workflow://{wf.id}",
        "name": wf.name,
        "mimeType": "application/json",
        "text": json.dumps(redact_sensitive(wf.data)),
    })


MCP_PROMPTS: list[dict[str, Any]] = [
    {
        "name": "summarize-execution",
        "description": "Human-readable summary of a workflow execution for an operator.",
        "arguments": [{"name": "execution", "description": "Execution id", "required": True}],
        "messages": [{
            "role": "user",
            "content": (
                "Summarize workflow execution {execution} for an on-call operator: "
                "final status, failing node (if any) with its error code, total duration, "
                "and the single most useful next action. Be concise."
            ),
        }],
    },
    {
        "name": "draft-lead-sync",
        "description": "Draft the Salesforce Lead sync workflow (search → branch → upsert).",
        "arguments": [
            {"name": "object", "description": "Salesforce object (default Lead)", "required": False},
        ],
        "messages": [{
            "role": "user",
            "content": (
                "Draft a workflow that searches {object} by Email and updates it when found, "
                "otherwise creates it. Use the salesforce connector operations search/update/create "
                "and an if_condition on the search result's `found` field."
            ),
        }],
    },
    {
        "name": "explain-workflow",
        "description": "Explain what a workflow does, node by node.",
        "arguments": [{"name": "workflow_uri", "description": "workflow://{id} resource uri", "required": True}],
        "messages": [{
            "role": "user",
            "content": (
                "Read resource {workflow_uri} and explain what this automation does step by step, "
                "including triggers, credentials it needs, and any external side effects."
            ),
        }],
    },
]


@router.get("/api/mcp/prompts")
def list_mcp_prompts(user: User = Depends(get_current_user)) -> dict:
    """Prompt library: reusable agent prompts with argument placeholders."""
    return ok(MCP_PROMPTS)


# --- MCP API Endpoints ---

@router.get("/api/mcp/tools")
def list_mcp_tools(user: User = Depends(get_current_user)) -> dict:
    """List available MCP tools (account export tools included)."""
    return ok([t.model_dump() for t in MCP_TOOLS])


def _execute_mcp_tool(name: str, args: dict[str, Any], user: User, db) -> Any:
    """Execute one registered MCP tool with full workspace & ownership scoping."""
    tool = next((t for t in MCP_TOOLS if t.name == name), None)
    if tool is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"Tool not found: {name}")
    payload = MCPToolCall(name=name, arguments=args)

    try:
        if payload.name == "list_workflows":
            from sqlalchemy import select
            ids = accessible_ids(db, user)
            if not ids:
                result = []
            else:
                stmt = select(WorkflowRecord).where(
                    WorkflowRecord.id.in_(ids), WorkflowRecord.deleted_at.is_(None)
                )
                if "workspace_id" in args:
                    stmt = stmt.where(WorkflowRecord.workspace_id == args["workspace_id"])
                stmt = stmt.order_by(WorkflowRecord.updated_at.desc()).limit(20)
                wfs = db.execute(stmt).scalars().all()
                result = [{
                    "id": w.id,
                    "name": w.name,
                    "active": w.active,
                    "node_count": len((w.data or {}).get("nodes", [])),
                    "updated_at": str(w.updated_at),
                } for w in wfs]

        elif payload.name == "get_workflow":
            perm = get_permission(db, args["workflow_id"], user)
            if perm is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
            wf = db.get(WorkflowRecord, args["workflow_id"])
            from app.engine.redact import redact_sensitive

            result = {
                "id": wf.id,
                "name": wf.name,
                "active": wf.active,
                "data": redact_sensitive(wf.data),
            }

        elif payload.name == "trigger_workflow":
            from app.api.executions import start_execution, workflow_workspace
            perm = get_permission(db, args["workflow_id"], user)
            if perm is None or perm == PERMISSION_VIEW:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found or insufficient permissions.")
            wf = db.get(WorkflowRecord, args["workflow_id"])
            input_data = args.get("input_data") or {}
            trigger_items = input_data if isinstance(input_data, list) else [input_data]
            ws_id = workflow_workspace(db, wf.id)
            exec_id = start_execution(
                db,
                workflow_id=wf.id,
                user_id=user.id,
                version=wf.version,
                workflow_data=wf.data,
                trigger="mcp",
                trigger_items=trigger_items,
                workspace_id=ws_id,
            )
            result = {"execution_id": exec_id, "status": "queued"}

        elif payload.name == "get_execution":
            exec_rec = db.get(Execution, args["execution_id"])
            if exec_rec is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
            # Check the user has access to the execution's workflow
            perm = get_permission(db, exec_rec.workflow_id, user)
            if perm is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Execution not found.")
            outputs = (exec_rec.results or {}).get("outputs")
            from app.engine.redact import redact_sensitive

            result = {
                "id": exec_rec.id,
                "status": exec_rec.status,
                "trigger": exec_rec.trigger,
                "started_at": str(exec_rec.started_at),
                "finished_at": str(exec_rec.finished_at) if exec_rec.finished_at else None,
                "error": redact_sensitive(exec_rec.error),
                "node_statuses": exec_rec.node_statuses or {},
                "outputs": redact_sensitive(outputs or {}),
            }

        elif payload.name == "list_executions":
            from sqlalchemy import select
            ids = accessible_ids(db, user)
            if not ids:
                result = []
            else:
                stmt = select(Execution).where(
                    Execution.workflow_id.in_(ids)
                ).order_by(Execution.started_at.desc(), Execution.id.desc())
                if "workflow_id" in args:
                    stmt = stmt.where(Execution.workflow_id == args["workflow_id"])
                if "status" in args:
                    stmt = stmt.where(Execution.status == args["status"])
                stmt = stmt.limit(args.get("limit", 10))
                execs = db.execute(stmt).scalars().all()
                result = [{
                    "id": e.id,
                    "workflow_id": e.workflow_id,
                    "status": e.status,
                    "started_at": str(e.started_at),
                } for e in execs]

        elif payload.name == "create_backup":
            backup_name = args.get("name")
            if backup_name is not None and not (
                isinstance(backup_name, str)
                and 1 <= len(backup_name) <= 64
                and backup_name[0].isalnum()
                and all(c.isalnum() or c in "._-" for c in backup_name)
            ):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    "Invalid backup name: use 1-64 characters starting with a "
                    "letter or digit (letters, digits, '.', '_', '-').",
                )
            filepath = create_user_export(db, user.id, backup_name)
            log_event(
                db,
                "account.export_created",
                target_type="user",
                target_id=str(user.id),
                user_id=user.id,
                detail={"filename": filepath.name},
            )
            result = {"filename": filepath.name, "name": filepath.name}

        elif payload.name == "list_backups":
            result = list_user_exports(user.id)

        elif payload.name == "set_workflow_active":
            from app.api.workflows import _set_active_impl

            wf = db.get(WorkflowRecord, args["workflow_id"])
            if wf is None or wf.deleted_at is not None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Workflow not found.")
            active = bool(args["active"])
            if wf.user_id != user.id:
                raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the owner can change activation.")
            _set_active_impl(db, wf, user, active)
            result = {"id": wf.id, "active": active}

        elif payload.name == "use_template":
            from sqlalchemy import select

            from app.models import WorkflowTemplate

            tmpl = db.get(WorkflowTemplate, args["template_id"])
            if tmpl is None or (not tmpl.is_public and tmpl.created_by != user.id):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Template not found.")
            raw = tmpl.workflow_data
            doc = json.loads(raw) if isinstance(raw, str) else raw
            new_id = args.get("new_id") or f"wf_{uuid.uuid4().hex[:12]}"
            doc = {**doc, "id": new_id, "name": tmpl.name}
            from app.api.common import validate_workflow_payload

            workflow = validate_workflow_payload(doc, db=db, user_id=user.id)
            if db.get(WorkflowRecord, workflow.id) is not None:
                raise HTTPException(status.HTTP_409_CONFLICT, f"Workflow '{workflow.id}' already exists.")
            rec = WorkflowRecord(
                id=workflow.id,
                user_id=user.id,
                name=workflow.name,
                description=tmpl.description,
                version=1,
                data=workflow.model_dump(mode="json"),
                workspace_id=None,
            )
            db.add(rec)
            db.flush()
            try:
                from app.services.connector_installations import sync_workflow_dependencies

                sync_workflow_dependencies(db, rec.id, rec.data, None)
            except Exception:
                pass
            tmpl.use_count += 1
            db.commit()
            db.refresh(rec)
            result = {"id": rec.id, "name": rec.name}

        elif payload.name == "list_connectors":
            from app.connectors import ensure_builtin_connectors, get_registry as get_conn_registry
            from app.connectors.naming import is_hidden_in_catalog
            ensure_builtin_connectors()
            registry = get_conn_registry()
            from sqlalchemy import select as _select

            from app.models import GeneratedConnector

            hidden = set(db.scalars(
                _select(GeneratedConnector.connector_key).where(
                    GeneratedConnector.user_id != user.id
                )
            ).all())
            category_filter = args.get("category")
            definitions = [
                d for d in registry.list_definitions()
                if not is_hidden_in_catalog(d.connector_key)
                and d.connector_key not in hidden
            ]
            if category_filter:
                definitions = [d for d in definitions if d.category == category_filter]
            result = [
                {
                    "connector_key": d.connector_key,
                    "display_name": d.display_name,
                    "category": d.category,
                    "description": d.description,
                    "operations": list(d.operations.keys()),
                    "triggers": list(d.triggers.keys()),
                }
                for d in definitions
            ]

        elif payload.name == "search_knowledge":
            from app.rag import query_collection, RagAccess
            collection_id = args["collection_id"]
            query = args["query"]
            top_k = int(args.get("top_k", 4))
            access = RagAccess(user_id=user.id)
            query_res = query_collection(db, collection_id, query_text=query, access=access, top_k=top_k)
            result = query_res

        elif payload.name == "query_data_table":
            from sqlalchemy import select

            from app.models import DataTable, DataTableRow
            from app.api.workspaces import _require_ws_member
            table_id = args["table_id"]
            limit = min(int(args.get("limit", 20)), 100)
            tbl = db.get(DataTable, table_id)
            if tbl is None:
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Table not found.")
            if not _require_ws_member(db, tbl.workspace_id, user):
                raise HTTPException(status.HTTP_404_NOT_FOUND, "Table not found.")
            rows = db.scalars(
                select(DataTableRow).where(DataTableRow.table_id == table_id).limit(limit)
            ).all()
            result = [
                {"id": r.id, "data": r.data, "created_at": str(r.created_at)}
                for r in rows
            ]

        else:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Unknown tool: {payload.name}")

        return result

    except HTTPException:
        raise
    except Exception as e:
        logger.error("MCP tool call failed: %s", e)
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "Tool execution failed.")


@router.post("/api/mcp/call")
async def call_mcp_tool(
    payload: MCPToolCall,
    user: User = Depends(get_current_user),
    db=Depends(get_db),
) -> dict:
    """Execute an MCP tool."""
    result = _execute_mcp_tool(payload.name, payload.arguments or {}, user, db)
    return ok(result)


@router.get("/api/mcp")
def mcp_transport_info(request: Request, user: User = Depends(get_current_user)):
    """Streamable HTTP discovery & SSE endpoint for external MCP clients."""
    accept = (request.headers.get("accept") or "").lower()
    if "text/event-stream" in accept:
        def _sse_stream():
            yield "event: endpoint\ndata: /api/mcp\n\n"
            yield (
                "event: server\n"
                f"data: {json.dumps({'name': 'flowsmith', 'protocolVersion': '2024-11-05'})}\n\n"
            )
        return StreamingResponse(_sse_stream(), media_type="text/event-stream")
    return ok({
        "name": "flowsmith",
        "protocolVersion": "2024-11-05",
        "transport": "streamable-http",
        "endpoints": {
            "jsonrpc": "/api/mcp",
            "tools": "/api/mcp/tools",
            "call": "/api/mcp/call",
            "resources": "/api/mcp/resources",
            "prompts": "/api/mcp/prompts",
        },
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": False, "listChanged": False},
            "prompts": {"listChanged": False},
        },
    })


@router.post("/api/mcp")
def mcp_jsonrpc(
    body: dict[str, Any],
    user: User = Depends(get_current_user),
    db=Depends(get_db),
):
    """MCP JSON-RPC 2.0 handler for Claude Desktop, Cursor, and Antigravity."""
    rpc_id = body.get("id")
    method = str(body.get("method") or "")
    raw_params = body.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}

    def _rpc_ok(res: Any) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": rpc_id, "result": res}

    def _rpc_err(code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": rpc_id, "error": {"code": code, "message": message}}

    if method == "notifications/initialized":
        return Response(status_code=status.HTTP_202_ACCEPTED)
    if method == "initialize":
        return _rpc_ok({
            "protocolVersion": params.get("protocolVersion") or "2024-11-05",
            "serverInfo": {"name": "flowsmith", "version": "1.6.0"},
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False},
                "prompts": {"listChanged": False},
            },
        })
    if method == "ping":
        return _rpc_ok({})
    if method == "tools/list":
        return _rpc_ok({
            "tools": [
                {
                    "name": t.name,
                    "description": t.description,
                    "inputSchema": t.input_schema,
                }
                for t in MCP_TOOLS
            ]
        })
    if method == "tools/call":
        name = str(params.get("name") or "")
        raw_args = params.get("arguments")
        arguments: dict[str, Any] = raw_args if isinstance(raw_args, dict) else {}
        try:
            res = _execute_mcp_tool(name, arguments, user, db)
            return _rpc_ok({
                "content": [{"type": "text", "text": json.dumps(res, default=str)}],
                "isError": False,
            })
        except HTTPException as exc:
            return _rpc_ok({
                "content": [{"type": "text", "text": str(exc.detail)}],
                "isError": True,
            })
    if method == "resources/list":
        resources = list_mcp_resources(user=user, db=db).get("data", [])
        return _rpc_ok({"resources": resources})
    if method == "resources/read":
        uri = str(params.get("uri") or "")
        if not uri.startswith("workflow://"):
            return _rpc_err(-32602, f"Unsupported resource URI: {uri}")
        wf_id = uri.removeprefix("workflow://")
        try:
            content = read_mcp_resource(workflow_id=wf_id, user=user, db=db).get("data", {})
            return _rpc_ok({"contents": [content]})
        except HTTPException as exc:
            return _rpc_err(-32004, str(exc.detail))
    if method == "prompts/list":
        return _rpc_ok({"prompts": MCP_PROMPTS})
    if method == "prompts/get":
        pname = str(params.get("name") or "")
        prompt = next((p for p in MCP_PROMPTS if p["name"] == pname), None)
        if prompt is None:
            return _rpc_err(-32602, f"Prompt not found: {pname}")
        return _rpc_ok(prompt)
    return _rpc_err(-32601, f"Method not found: {method}")
