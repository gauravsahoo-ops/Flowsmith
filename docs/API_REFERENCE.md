# Flowsmith Generated API Reference

> **Generated:** 2026-11-26 from the FastAPI application schema (version `1.6.0`).  
> **Regenerate:** `.venv/Scripts/python.exe scripts/generate_api_reference.py`  
> **Machine-readable schema:** [`openapi.json`](openapi.json)  
> **Coverage:** 245 paths, 302 operations, 96 component schemas.

This file is a complete route inventory generated directly from the running
application. It complements, but does not replace, the authentication,
envelope, websocket, and error conventions in [`API_GUIDE.md`](API_GUIDE.md).

## Conventions

- All application routes are mounted under `/api` unless the generated path says otherwise.
- Private routes require a bearer JWT or the configured API-key header. Authentication
  requirements are enforced through FastAPI dependencies and are therefore not fully
  represented in the generated OpenAPI security metadata; use `API_GUIDE.md` for the
  authoritative authentication contract.
- Successful responses normally use `{"data": ...}`; errors use FastAPI's `{"detail": ...}` shape.
- Request and response schema names refer to the component definitions in `openapi.json`.
- This document is generated from code, so it cannot silently drift from the route table.

## Endpoint summary

| Tag | Operations |
| :--- | ---: |
| [`admin`](#admin) | 1 |
| [`ai`](#ai) | 27 |
| [`approvals`](#approvals) | 3 |
| [`audit`](#audit) | 1 |
| [`auth`](#auth) | 27 |
| [`branding`](#branding) | 4 |
| [`code`](#code) | 1 |
| [`connector-packs`](#connector-packs) | 5 |
| [`connectors`](#connectors) | 14 |
| [`credentials`](#credentials) | 19 |
| [`data-tables`](#data-tables) | 17 |
| [`executions`](#executions) | 22 |
| [`files`](#files) | 7 |
| [`health`](#health) | 3 |
| [`help`](#help) | 1 |
| [`integrations`](#integrations) | 6 |
| [`llm`](#llm) | 6 |
| [`mcp`](#mcp) | 7 |
| [`metrics`](#metrics) | 1 |
| [`monitoring`](#monitoring) | 5 |
| [`nodes`](#nodes) | 3 |
| [`notifications`](#notifications) | 8 |
| [`oauth`](#oauth) | 2 |
| [`provider-webhooks`](#provider-webhooks) | 3 |
| [`rag`](#rag) | 10 |
| [`salesforce-triggers`](#salesforce-triggers) | 1 |
| [`saml`](#saml) | 6 |
| [`scim`](#scim) | 15 |
| [`sso`](#sso) | 4 |
| [`untagged`](#untagged) | 35 |
| [`users`](#users) | 2 |
| [`webhooks`](#webhooks) | 6 |
| [`workflow-api`](#workflow-api) | 1 |
| [`workflow-tests`](#workflow-tests) | 6 |
| [`workflows`](#workflows) | 23 |

| **Total** | **302** |

---


## admin

### `POST /api/admin/maintenance/prune`

**Prune Endpoint**

- Operation ID: `prune_endpoint_api_admin_maintenance_prune_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `PruneRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `days` | integer \| null |  | Override the retention window. |
| `dry_run` | boolean |  | Preview only; deletes nothing when true. |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## ai

### `POST /api/ai/auto-fix`

**Auto Fix Endpoint**

Diagnose a node failure and propose fixed parameters to self-heal the workflow.

- Operation ID: `auto_fix_endpoint_api_ai_auto_fix_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `AutoFixRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `node_id` | string | required |  |
| `error_message` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/capabilities`

**Get Capabilities**

Search registered nodes and connector capabilities.

- Operation ID: `get_capabilities_api_ai_capabilities_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `q` | query | no | string |  |
| `limit` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/chat`

**Chat With Agent**

Live interactive chat with Flowsmith's autonomous AI Agent and LLM.

- Operation ID: `chat_with_agent_api_ai_chat_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ChatRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `message` | string | required |  |
| `session_id` | string |  |  |
| `workflow_id` | string \| null |  |  |
| `credential_id` | string \| null |  |  |
| `model` | string \| null |  |  |
| `tools` | array<string> \| null |  |  |
| `instructions` | string \| null |  |  |
| `memory_type` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/compile`

**Compile Ir Endpoint**

Compile WorkflowIR into a concrete Flowsmith DAG document.

- Operation ID: `compile_ir_endpoint_api_ai_compile_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CompileIRRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `ir` | map<any> | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/document-workflow`

**Document Workflow**

Markdown reference doc. The skeleton is generated deterministically; the model only adds the overview paragraph (and may be absent).

- Operation ID: `document_workflow_api_ai_document_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowRefRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/explain`

**Explain Failure**

AI error assistant: explain the failing step of an execution.

- Operation ID: `explain_failure_api_ai_explain_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ExplainRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `execution_id` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/explain-draft`

**Explain Draft Endpoint**

Generate business and technical explanation for a draft workflow, with optional failure diagnosis.

- Operation ID: `explain_draft_endpoint_api_ai_explain_draft_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ExplainDraftRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `failure_context` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/explain-workflow`

**Explain Workflow**

Plain-language walkthrough, grounded in the actual graph.

- Operation ID: `explain_workflow_api_ai_explain_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowRefRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/generate-workflow`

**Generate Workflow**

Natural-language workflow generation (Phase 15).  The planner prompt is rendered from the LIVE node/connector registries, and the candidate is validated against reality (node existence, operations, parameter schemas, connections, expressions, credentials). Returns a PREVIEW — nothing is persisted here; the client must explicitly create the workflow (user approval), and it is born a draft that never auto-activates.

- Operation ID: `generate_workflow_api_ai_generate_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `GenerateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | string | required |  |
| `credential_id` | string \| null |  |  |
| `existing_workflow` | map<any> \| null |  |  |
| `history` | array<map<any>> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/intent`

**Extract Intent Endpoint**

Extract structured intent and clarification questions from natural language requirements.

- Operation ID: `extract_intent_endpoint_api_ai_intent_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `IntentRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `prompt` | string | required |  |
| `mode` | string |  |  |
| `credential_id` | string \| null |  |  |
| `existing_workflow` | map<any> \| null |  |  |
| `answers` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/memory/{session_id}`

**Get Ai Memory**

Inspect active conversation memory for a given session.

- Operation ID: `get_ai_memory_api_ai_memory__session_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `workflow_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/ai/memory/{session_id}`

**Clear Ai Memory**

Clear active conversation memory for a given session.

- Operation ID: `clear_ai_memory_api_ai_memory__session_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `workflow_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/memory/{session_id}/entities`

**Get Ai Memory Entities**

Retrieve all entity facts stored for this session.

- Operation ID: `get_ai_memory_entities_api_ai_memory__session_id__entities_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `workflow_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/memory/{session_id}/entities`

**Upsert Ai Memory Entities**

Persist structured entity facts or extract entities from text into Complete Memory.

- Operation ID: `upsert_ai_memory_entities_api_ai_memory__session_id__entities_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `EntityUpsertRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `entities` | map<any> |  |  |
| `text_to_extract` | string \| null |  |  |
| `workflow_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/memory/{session_id}/notes`

**List Ai Memory Notes**

List scratchpad working notes.

- Operation ID: `list_ai_memory_notes_api_ai_memory__session_id__notes_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `tag` | query | no | string \| null |  |
| `workflow_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/memory/{session_id}/notes`

**Upsert Ai Memory Note**

Set working scratchpad note in Complete Memory.

- Operation ID: `upsert_ai_memory_note_api_ai_memory__session_id__notes_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `NoteUpsertRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `key` | string | required |  |
| `content` | string | required |  |
| `tags` | array<string> \| null |  |  |
| `workflow_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/memory/{session_id}/search`

**Search Ai Memory**

Semantic and lexical recall across all memory tiers without requiring an external LLM.

- Operation ID: `search_ai_memory_api_ai_memory__session_id__search_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `q` | query | yes | string |  |
| `top_k` | query | no | integer |  |
| `workflow_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/modify-workflow`

**Modify Workflow Endpoint**

Apply surgical natural language modification to an existing workflow and return diff.

- Operation ID: `modify_workflow_endpoint_api_ai_modify_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ModifyWorkflowRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `instruction` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/optimize-draft`

**Optimize Draft Endpoint**

Propose surgical optimizations for cost, latency, or reliability on a draft workflow.

- Operation ID: `optimize_draft_endpoint_api_ai_optimize_draft_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `OptimizeDraftRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `dimension` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/optimize-workflow`

**Optimize Workflow**

Deterministic reliability findings + optional advisory narrative. Findings are computed by rules (always correct); the model only explains. Fixes are PREVIEWS � nothing is applied.

- Operation ID: `optimize_workflow_api_ai_optimize_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowRefRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/repair-workflow`

**Repair Workflow Endpoint**

Analyze workflow failure and construct validated repair proposal with diff.

- Operation ID: `repair_workflow_endpoint_api_ai_repair_workflow_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RepairWorkflowRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `error_message` | string | required |  |
| `execution_trace` | array<map<any>> \| null |  |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/simulate`

**Simulate Endpoint**

Safely simulate workflow execution with synthetic data propagation and latency estimation.

- Operation ID: `simulate_endpoint_api_ai_simulate_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `SimulateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `mock_input` | map<any> \| null |  |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/ai/status`

**Ai Status**

- Operation ID: `ai_status_api_ai_status_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/suggest-expression`

**Suggest Expression Endpoint**

One validated {{ }} expression from a plain-language description, preview-evaluated against a sample item (provided or from history).

- Operation ID: `suggest_expression_endpoint_api_ai_suggest_expression_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `SuggestExpressionRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `description` | string | required |  |
| `workflow_id` | string \| null |  |  |
| `node_id` | string \| null |  |  |
| `sample_item` | map<any> \| null |  |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/suggest-mapping`

**Suggest Mapping**

Field-mapping suggestions grounded in the last execution's real upstream output shapes; every expression is linted before display.

- Operation ID: `suggest_mapping_api_ai_suggest_mapping_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `SuggestMappingRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `node_id` | string | required |  |
| `intent` | string |  |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/suggest-node-config`

**Suggest Node Config**

Parameter suggestions for one node type, validated against the node's REAL schema / connector operation contract.

- Operation ID: `suggest_node_config_api_ai_suggest_node_config_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `SuggestConfigRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `node_type` | string | required |  |
| `operation` | string \| null |  |  |
| `intent` | string | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/ai/validate-pipeline`

**Validate Pipeline Endpoint**

Run full 6-stage validation across structural, connector, data, credential, runtime and security.

- Operation ID: `validate_pipeline_endpoint_api_ai_validate_pipeline_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `PipelineValidationRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow` | map<any> | required |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## approvals

### `GET /api/approvals`

**List Approvals**

List approval requests for workflows the caller can access.

- Operation ID: `list_approvals_api_approvals_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `status` | query | no | string \| null |  |
| `limit` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/approvals/{request_id}`

**Get Approval**

- Operation ID: `get_approval_api_approvals__request_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `request_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/approvals/{request_id}/decide`

**Decide Approval**

- Operation ID: `decide_approval_api_approvals__request_id__decide_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `request_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `DecisionBody`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `approved` | boolean | required |  |
| `nonce` | string | required |  |
| `comment` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## audit

### `GET /api/audit`

**List Events**

- Operation ID: `list_events_api_audit_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `action` | query | no | string \| null |  |
| `user_id` | query | no | integer \| null |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## auth

### `POST /api/auth/forgot-password`

**Forgot Password**

Always 200 (no account enumeration). Stores a hashed single-use token and emails the reset link; the link is never returned in the response.

- Operation ID: `forgot_password_api_auth_forgot_password_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `ForgotPasswordRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `email` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/login`

**Login**

- Operation ID: `login_api_auth_login_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `LoginRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `email` | string | required |  |
| `password` | string | required |  |
| `remember_device` | boolean |  |  |
| `auto_renew` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/logout`

**Logout**

Revoke the current token and invalidate its AuthSession.

- Operation ID: `logout_api_auth_logout_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/me`

**Get Me**

Return the authenticated user profile.

- Operation ID: `get_me_api_auth_me_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/mfa`

**Mfa Status**

- Operation ID: `mfa_status_api_auth_mfa_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/disable`

**Mfa Disable**

- Operation ID: `mfa_disable_api_auth_mfa_disable_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MfaDisableRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `password` | string | required |  |
| `code` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/enable`

**Mfa Enable**

- Operation ID: `mfa_enable_api_auth_mfa_enable_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MfaEnableRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `password` | string | required |  |
| `code` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/enroll/complete`

**Mfa Enrollment Complete**

Verify the first code and immediately issue the normal login token.

- Operation ID: `mfa_enrollment_complete_api_auth_mfa_enroll_complete_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `MfaEnrollmentCompleteRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `enrollment_token` | string | required |  |
| `code` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/enroll/start`

**Mfa Enrollment Start**

Start forced MFA enrollment using the short-lived post-password token.

- Operation ID: `mfa_enrollment_start_api_auth_mfa_enroll_start_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `MfaEnrollmentStartRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `enrollment_token` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/setup`

**Mfa Setup**

Generate a new TOTP secret; enrollment is completed by /mfa/enable.

- Operation ID: `mfa_setup_api_auth_mfa_setup_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MfaSetupRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `password` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/mfa/verify`

**Mfa Verify**

Exchange a short-lived MFA challenge plus a TOTP code for a real token.  The challenge token is deliberately not a bearer token: authenticate_token rejects any JWT carrying a ``purpose`` claim.

- Operation ID: `mfa_verify_api_auth_mfa_verify_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `MfaVerifyRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `challenge_token` | string | required |  |
| `code` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/register`

**Register**

- Operation ID: `register_api_auth_register_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `RegisterRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `email` | string | required |  |
| `password` | string | required |  |
| `invite_code` | string \| null |  |  |
| `bootstrap_token` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/reset-password`

**Reset Password**

Consume a single-use token and set the new password.

- Operation ID: `reset_password_api_auth_reset_password_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `ResetPasswordRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `token` | string | required |  |
| `new_password` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sessions`

**List Sessions**

List all active Flowsmith login sessions for the current user.

- Operation ID: `list_sessions_api_auth_sessions_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/sessions/renew`

**Renew Session**

Renew the current application session using sliding expiration.

- Operation ID: `renew_session_api_auth_sessions_renew_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/sessions/revoke-all`

**Revoke All User Sessions**

Revoke all sessions for this user, sparing the current session.

- Operation ID: `revoke_all_user_sessions_api_auth_sessions_revoke_all_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sessions/settings`

**Get User Session Settings**

Get active session preferences for the current device and user.

- Operation ID: `get_user_session_settings_api_auth_sessions_settings_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /api/auth/sessions/settings`

**Update User Session Settings**

Update auto_renew and remember_device preferences.

- Operation ID: `update_user_session_settings_api_auth_sessions_settings_put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `SessionSettingsRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `auto_renew` | boolean \| null |  |  |
| `remember_device` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/sessions/{session_id}/revoke`

**Revoke Single Session**

Revoke a specific active session.

- Operation ID: `revoke_single_session_api_auth_sessions__session_id__revoke_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `session_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/webauthn`

**Webauthn Status**

- Operation ID: `webauthn_status_api_auth_webauthn_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/webauthn/authenticate/complete`

**Webauthn Authenticate Complete**

- Operation ID: `webauthn_authenticate_complete_api_auth_webauthn_authenticate_complete_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `WebAuthnAuthenticateCompleteRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `webauthn_token` | string | required |  |
| `credential` | map<any> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/webauthn/conditional/complete`

**Webauthn Conditional Complete**

Passwordless passkey login using a discoverable credential.

- Operation ID: `webauthn_conditional_complete_api_auth_webauthn_conditional_complete_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `WebAuthnAuthenticateCompleteRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `webauthn_token` | string | required |  |
| `credential` | map<any> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/webauthn/conditional/options`

**Webauthn Conditional Options**

Return discoverable-credential options for passkey autofill/passwordless login.

- Operation ID: `webauthn_conditional_options_api_auth_webauthn_conditional_options_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |

---

### `POST /api/auth/webauthn/register/complete`

**Webauthn Register Complete**

- Operation ID: `webauthn_register_complete_api_auth_webauthn_register_complete_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `WebAuthnRegisterCompleteRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `registration_token` | string | required |  |
| `credential` | map<any> | required |  |
| `name` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/webauthn/register/options`

**Webauthn Register Options**

- Operation ID: `webauthn_register_options_api_auth_webauthn_register_options_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WebAuthnRegisterOptionsRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `password` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/auth/webauthn/{credential_id}`

**Webauthn Delete**

- Operation ID: `webauthn_delete_api_auth_webauthn__credential_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/ws-ticket`

**Post Ws Ticket**

One-time, short-TTL ticket for the WebSocket handshake.  Lets the live-execution socket authenticate via ?ticket= instead of the raw bearer token (?token= leaked JWTs into logs/proxies).

- Operation ID: `post_ws_ticket_api_auth_ws_ticket_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## branding

### `GET /api/branding`

**Get Branding**

Public fallback branding used before login.

- Operation ID: `get_branding_api_branding_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |

---

### `PUT /api/branding`

**Update Branding**

Update the caller's private branding (white-labeling).

- Operation ID: `update_branding_api_branding_put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `BrandingUpdateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `app_name` | string \| null |  |  |
| `tagline` | string \| null |  |  |
| `logo_url` | string \| null |  |  |
| `logo_data` | string \| null |  |  |
| `favicon_url` | string \| null |  |  |
| `primary_color` | string \| null |  |  |
| `documentation_url` | string \| null |  |  |
| `support_email` | string \| null |  |  |
| `copyright_text` | string \| null |  |  |
| `custom_css` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/branding/me`

**Get My Branding**

Branding for the signed-in user, falling back to the platform default.

- Operation ID: `get_my_branding_api_branding_me_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/branding/reset`

**Reset Branding**

Reset the caller's private branding to the platform default.

- Operation ID: `reset_branding_api_branding_reset_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## code

### `POST /api/nodes/code/validate`

**Validate Code**

- Operation ID: `validate_code_api_nodes_code_validate_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ValidateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `code` | string | required |  |
| `language` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## connector-packs

### `GET /api/connector-packs`

**List Connector Packs**

List installed connector packs (authenticated read access).

- Operation ID: `list_connector_packs_api_connector_packs_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connector-packs/install`

**Install Connector Pack**

Install a connector pack for the caller's account.

- Operation ID: `install_connector_pack_api_connector_packs_install_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `InstallPackRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `manifest` | map<any> \| null |  |  |
| `manifest_url` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connector-packs/registry/preview`

**Preview Connector Registry**

Fetch and verify a signed registry index without installing anything.

- Operation ID: `preview_connector_registry_api_connector_packs_registry_preview_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RegistryPreviewRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `registry_url` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/connector-packs/{connector_key}`

**Uninstall Connector Pack**

Uninstall the caller's generated pack and its pack-owned templates.

- Operation ID: `uninstall_connector_pack_api_connector_packs__connector_key__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connector-packs/{connector_key}/upgrade`

**Upgrade Connector Pack**

Upgrade an installed pack from a signed/inline manifest.

- Operation ID: `upgrade_connector_pack_api_connector_packs__connector_key__upgrade_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `InstallPackRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `manifest` | map<any> \| null |  |  |
| `manifest_url` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## connectors

### `GET /api/connectors`

**List Connectors**

List the account's connectors (built-ins plus its generated ones).

- Operation ID: `list_connectors_api_connectors_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/diagnostics/summary`

**Get Connector Certification Summary**

Return a diagnostic audit of the caller's connector catalog.

- Operation ID: `get_connector_certification_summary_api_connectors_diagnostics_summary_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/hubspot/objects`

**List Hubspot Objects**

Standard + custom CRM object types for the connected portal.

- Operation ID: `list_hubspot_objects_api_connectors_hubspot_objects_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | query | no | string \| null |  |
| `refresh` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connectors/import-openapi`

**Import Openapi**

Generate and register a private connector for the caller's account.

- Operation ID: `import_openapi_api_connectors_import_openapi_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ImportOpenApiRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `spec` | object | required |  |
| `name` | string | required |  |
| `title` | string |  |  |
| `category` | string |  |  |
| `base_url` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connectors/preview-openapi`

**Preview Openapi**

Preview an OpenAPI/Swagger spec before importing.

- Operation ID: `preview_openapi_api_connectors_preview_openapi_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `PreviewOpenApiRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `spec` | object | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/salesforce/objects`

**List Objects**

Object discovery: every sobject in the connected org.

- Operation ID: `list_objects_api_connectors_salesforce_objects_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | query | no | string \| null |  |
| `refresh` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/salesforce/resources`

**Get Resource Matrix**

Single source: resource → valid operations (no credential needed).

- Operation ID: `get_resource_matrix_api_connectors_salesforce_resources_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/salesforce/schema/{object_name}`

**Describe Object Schema**

Field discovery: rich field metadata for one object.

- Operation ID: `describe_object_schema_api_connectors_salesforce_schema__object_name__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `object_name` | path | yes | string |  |
| `credential_id` | query | no | string \| null |  |
| `refresh` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/{connector_key}`

**Get Connector**

Get connector definition by key.

- Operation ID: `get_connector_api_connectors__connector_key__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/{connector_key}/credential-types`

**Get Connector Credential Types**

Get credential type definitions for a connector.

- Operation ID: `get_connector_credential_types_api_connectors__connector_key__credential_types_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/{connector_key}/diagnose`

**Diagnose Connector Endpoint**

Perform a comprehensive diagnostic inspection and live probe on a connector.

- Operation ID: `diagnose_connector_endpoint_api_connectors__connector_key__diagnose_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `ConnectorDiagnoseBody \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/connectors/{connector_key}/diagnose`

**Diagnose Connector Endpoint**

Perform a comprehensive diagnostic inspection and live probe on a connector.

- Operation ID: `diagnose_connector_endpoint_api_connectors__connector_key__diagnose_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `ConnectorDiagnoseBody \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/{connector_key}/operations`

**Get Connector Operations**

Get operation definitions for a connector.

- Operation ID: `get_connector_operations_api_connectors__connector_key__operations_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/connectors/{connector_key}/triggers`

**Get Connector Triggers**

Get trigger definitions for a connector.

- Operation ID: `get_connector_triggers_api_connectors__connector_key__triggers_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `connector_key` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## credentials

### `GET /api/credentials`

**List Credentials**

- Operation ID: `list_credentials_api_credentials_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials`

**Create Credential**

- Operation ID: `create_credential_api_credentials_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CredentialCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `type` | string | required |  |
| `data` | map<any> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/auth-metadata`

**Credential Auth Metadata**

Return authentication metadata for the caller's connector catalog.

- Operation ID: `credential_auth_metadata_api_credentials_auth_metadata_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/oauth-config/{provider}`

**Get Oauth Provider Config**

Check if OAuth Connected App credentials exist in database for this provider.

- Operation ID: `get_oauth_provider_config_api_credentials_oauth_config__provider__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials/oauth-config/{provider}`

**Save Oauth Provider Config**

Save or update OAuth Connected App credentials in the database (Fernet-encrypted).

- Operation ID: `save_oauth_provider_config_api_credentials_oauth_config__provider__post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `OAuthConfigPayload`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `client_id` | string | required |  |
| `client_secret` | string | required |  |
| `login_url` | string \| null |  |  |
| `redirect_uri` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/predefined`

**Predefined Credentials**

List predefined credential types with implemented flag.

- Operation ID: `predefined_credentials_api_credentials_predefined_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/providers`

**Credential Providers**

List auth providers (generic + capability report).

- Operation ID: `credential_providers_api_credentials_providers_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/types`

**Credential Types**

- Operation ID: `credential_types_api_credentials_types_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /api/credentials/{credential_id}`

**Update Credential**

Rotate/update credential name or secrets without changing its credential ID, preserving workflows.

- Operation ID: `update_credential_api_credentials__credential_id__put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CredentialUpdateBody`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `data` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/credentials/{credential_id}`

**Update Credential**

Rotate/update credential name or secrets without changing its credential ID, preserving workflows.

- Operation ID: `update_credential_api_credentials__credential_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CredentialUpdateBody`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `data` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/credentials/{credential_id}`

**Delete Credential**

- Operation ID: `delete_credential_api_credentials__credential_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `204` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/credentials/{credential_id}/config`

**Update Credential Config**

Update connection/OAuth config (client_id, client_secret, login_url) directly in the database.

- Operation ID: `update_credential_config_api_credentials__credential_id__config_patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CredentialUpdateConfig`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `client_id` | string \| null |  |  |
| `client_secret` | string \| null |  |  |
| `login_url` | string \| null |  |  |
| `instance_url` | string \| null |  |  |
| `private_token` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/{credential_id}/history`

**Get Credential Recovery History**

Return sanitized audit trail of credential recovery events.

- Operation ID: `get_credential_recovery_history_api_credentials__credential_id__history_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials/{credential_id}/logout`

**Logout Credential**

Total credential logout: revokes active tokens with upstream provider and removes credential.

- Operation ID: `logout_credential_api_credentials__credential_id__logout_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/credentials/{credential_id}/policy`

**Get Credential Policy**

Get connection authentication policy, health status, and provider capabilities.

- Operation ID: `get_credential_policy_api_credentials__credential_id__policy_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/credentials/{credential_id}/policy`

**Update Credential Policy**

Update connection recovery mode and notification preferences.

- Operation ID: `update_credential_policy_api_credentials__credential_id__policy_patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ConnectionPolicyUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `mode` | string \| null |  |  |
| `notify_in_app` | boolean \| null |  |  |
| `notify_email` | boolean \| null |  |  |
| `notify_on_recovery_failure` | boolean \| null |  |  |
| `notify_on_upcoming_expiry` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials/{credential_id}/reconnect`

**Reconnect Credential Endpoint**

Explicitly trigger background reconnection / token renewal for a credential.

- Operation ID: `reconnect_credential_endpoint_api_credentials__credential_id__reconnect_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials/{credential_id}/recover`

**Recover Credential Endpoint**

Manually trigger background credential recovery and token renewal.

- Operation ID: `recover_credential_endpoint_api_credentials__credential_id__recover_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/credentials/{credential_id}/test`

**Test Credential**

Test a credential's validity without exposing secrets (spec 12).  Side effect (documented): when the stored credential is expired or its live probe fails AND it supports background reconnect (refresh token / Salesforce password flow), the endpoint refreshes it once via ``reconnect_credential`` (persisting rotated tokens, audited as ``credential.reconnect``) and re-probes before returning.

- Operation ID: `test_credential_api_credentials__credential_id__test_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## data-tables

### `GET /api/data-tables`

**List Tables**

- Operation ID: `list_tables_api_data_tables_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workspace_id` | query | no | string \| null |  |
| `search` | query | no | string \| null |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables`

**Create Table**

- Operation ID: `create_table_api_data_tables_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `TableCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `description` | string |  |  |
| `workspace_id` | string | required |  |
| `columns` | array<ColumnCreate> |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/data-tables/{table_id}`

**Get Table**

- Operation ID: `get_table_api_data_tables__table_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/data-tables/{table_id}`

**Update Table**

- Operation ID: `update_table_api_data_tables__table_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `TableUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `description` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/data-tables/{table_id}`

**Delete Table**

- Operation ID: `delete_table_api_data_tables__table_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/columns`

**Create Column**

- Operation ID: `create_column_api_data_tables__table_id__columns_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ColumnCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `type` | string | required |  |
| `required` | boolean |  |  |
| `default_value` | string \| null |  |  |
| `position` | integer \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/columns/reorder`

**Reorder Columns**

- Operation ID: `reorder_columns_api_data_tables__table_id__columns_reorder_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/data-tables/{table_id}/columns/{column_id}`

**Update Column**

- Operation ID: `update_column_api_data_tables__table_id__columns__column_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `column_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ColumnUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `type` | string \| null |  |  |
| `required` | boolean \| null |  |  |
| `default_value` | string \| null |  |  |
| `position` | integer \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/data-tables/{table_id}/columns/{column_id}`

**Delete Column**

- Operation ID: `delete_column_api_data_tables__table_id__columns__column_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `column_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/data-tables/{table_id}/rows`

**List Rows**

- Operation ID: `list_rows_api_data_tables__table_id__rows_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `search` | query | no | string \| null |  |
| `sort_by` | query | no | string \| null |  |
| `sort_order` | query | no | string |  |
| `filters` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/rows`

**Create Row**

- Operation ID: `create_row_api_data_tables__table_id__rows_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RowCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `data` | map<any> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/rows/bulk`

**Bulk Create Rows**

- Operation ID: `bulk_create_rows_api_data_tables__table_id__rows_bulk_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `BulkRowsCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `rows` | array<map<any>> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/rows/bulk-delete`

**Bulk Delete Rows**

- Operation ID: `bulk_delete_rows_api_data_tables__table_id__rows_bulk_delete_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `BulkRowsDelete`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `ids` | array<string> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/data-tables/{table_id}/rows/bulk-update`

**Bulk Update Rows**

- Operation ID: `bulk_update_rows_api_data_tables__table_id__rows_bulk_update_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `BulkRowsUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `rows` | array<map<any>> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/data-tables/{table_id}/rows/{row_id}`

**Get Row**

- Operation ID: `get_row_api_data_tables__table_id__rows__row_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `row_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/data-tables/{table_id}/rows/{row_id}`

**Update Row**

- Operation ID: `update_row_api_data_tables__table_id__rows__row_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `row_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RowCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `data` | map<any> | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/data-tables/{table_id}/rows/{row_id}`

**Delete Row**

- Operation ID: `delete_row_api_data_tables__table_id__rows__row_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `table_id` | path | yes | string |  |
| `row_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## executions

### `GET /api/executions`

**List Executions**

- Operation ID: `list_executions_api_executions_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | query | no | string \| null |  |
| `status` | query | no | string \| null |  |
| `connector` | query | no | string \| null |  |
| `source_object` | query | no | string \| null |  |
| `destination_object` | query | no | string \| null |  |
| `http_status` | query | no | integer \| null |  |
| `error_type` | query | no | string \| null |  |
| `trigger` | query | no | string \| null |  |
| `search` | query | no | string \| null |  |
| `start_date` | query | no | string \| null |  |
| `end_date` | query | no | string \| null |  |
| `include_children` | query | no | boolean |  |
| `sort_by` | query | no | string |  |
| `sort_dir` | query | no | string |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/error-types`

**List Execution Error Types**

Return error categories that actually occur in accessible executions.  The UI used to hard-code a stale taxonomy, so filters such as ``AUTH_ERROR`` never matched the canonical ``AUTHENTICATION_ERROR``. Returning observed values keeps both legacy rows and the current taxonomy filterable.

- Operation ID: `list_execution_error_types_api_executions_error_types_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/export`

**Export Executions Csv**

Export filtered execution logs as a secure, tenant-scoped CSV with formula protection.

- Operation ID: `export_executions_csv_api_executions_export_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | query | no | string \| null |  |
| `status` | query | no | string \| null |  |
| `connector` | query | no | string \| null |  |
| `source_object` | query | no | string \| null |  |
| `destination_object` | query | no | string \| null |  |
| `http_status` | query | no | integer \| null |  |
| `error_type` | query | no | string \| null |  |
| `trigger` | query | no | string \| null |  |
| `search` | query | no | string \| null |  |
| `start_date` | query | no | string \| null |  |
| `end_date` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/universal-search`

**Universal Search Executions Endpoint**

YouTube-like Universal Search across all execution logs, steps, errors, and telemetry.

- Operation ID: `universal_search_executions_endpoint_api_executions_universal_search_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `q` | query | yes | string |  |
| `category` | query | no | string |  |
| `workflow_id` | query | no | string \| null |  |
| `status` | query | no | string \| null |  |
| `start_date` | query | no | string \| null |  |
| `end_date` | query | no | string \| null |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}`

**Get Execution**

- Operation ID: `get_execution_api_executions__execution_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `full` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/executions/{execution_id}/cancel`

**Cancel Execution**

- Operation ID: `cancel_execution_api_executions__execution_id__cancel_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/export`

**Export Execution**

Export execution trace and results as downloadable JSON or CSV audit file.

- Operation ID: `export_execution_api_executions__execution_id__export_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `format` | query | no | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/flamegraph`

**Get Execution Flamegraph Endpoint**

Return hierarchical waterfall/flamegraph data structure for the execution (Roadmap Initiative C).

- Operation ID: `get_execution_flamegraph_endpoint_api_executions__execution_id__flamegraph_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/items`

**Get Execution Items**

Paginated per-node snapshots (spec 9; polled by the canvas in M5).

- Operation ID: `get_execution_items_api_executions__execution_id__items_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/nodes/{node_id}/output`

**Get Execution Node Output**

Return the complete stored output for one node.  The normal execution payload is deliberately preview-sanitized for fast rendering.  This endpoint is the explicit, per-node escape hatch used by the output panel when the user asks to inspect the untruncated records.

- Operation ID: `get_execution_node_output_api_executions__execution_id__nodes__node_id__output_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `node_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/requests`

**List Execution Requests**

Return a lightweight page of outbound API calls for API inspector.

- Operation ID: `list_execution_requests_api_executions__execution_id__requests_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `request_id` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/requests/{request_id}`

**Get Execution Request Detail**

Lazy-load full payload and headers for one specific API call.

- Operation ID: `get_execution_request_detail_api_executions__execution_id__requests__request_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `request_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/executions/{execution_id}/resume`

**Resume Execution**

Resume a paused execution with an approve/reject decision or after authentication reconnect.

- Operation ID: `resume_execution_api_executions__execution_id__resume_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `approved` | query | no | boolean \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `ResumeRequest \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/retries`

**Get Execution Retries**

Return historical retry attempts linked to this execution.

- Operation ID: `get_execution_retries_api_executions__execution_id__retries_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/executions/{execution_id}/retry`

**Retry Execution**

Re-run snapshotted workflow version with retry tracking and idempotency.

- Operation ID: `retry_execution_api_executions__execution_id__retry_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `RetryRequest \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/status`

**Get Execution Status**

Lightweight execution poll endpoint.  The full execution payload includes the workflow snapshot, trace and results. A canvas polling every run does not need those on every tick; this endpoint keeps terminal-state polling cheap under concurrency.

- Operation ID: `get_execution_status_api_executions__execution_id__status_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/steps`

**Get Execution Steps**

Return structured DAG step telemetry for an execution.

- Operation ID: `get_execution_steps_api_executions__execution_id__steps_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/timeline`

**Get Execution Timeline**

Return chronological DAG timeline events for execution inspection.

- Operation ID: `get_execution_timeline_api_executions__execution_id__timeline_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/executions/{execution_id}/trace`

**Get Execution Trace**

Step-by-step run log for the debugger (M8 + Phase 13): each step records the node's inputs, outputs, error, status, duration and the structured attempt/retry counts. Sensitive-looking keys are masked.

- Operation ID: `get_execution_trace_api_executions__execution_id__trace_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `full` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/run`

**Run Workflow**

- Operation ID: `run_workflow_api_workflows__workflow_id__run_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `RunRequest \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/run-node`

**Run Single Node**

Execute a single node in isolation.  Reuses persisted upstream data from the latest (or specified) execution so the target node runs with real inputs. Useful for step-by-step debugging.

- Operation ID: `run_single_node_api_workflows__workflow_id__run_node_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RunNodeRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `node_id` | string | required |  |
| `source_execution_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/run-to-node`

**Run To Node**

Execute all nodes up to and including the specified node.  Downstream nodes are seeded as skipped so the engine only runs the chain leading to (and including) the target.

- Operation ID: `run_to_node_api_workflows__workflow_id__run_to_node_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RunToNodeRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `node_id` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## files

### `GET /api/files`

**List Files**

- Operation ID: `list_files_api_files_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workspace_id` | query | no | string \| null |  |
| `limit` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/files`

**Upload File**

- Operation ID: `upload_file_api_files_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `multipart/form-data`

Schema: `Body_upload_file_api_files_post`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `file` | string | required |  |
| `workspace_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/files/{file_id}`

**Get File Meta**

- Operation ID: `get_file_meta_api_files__file_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `file_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/files/{file_id}`

**Delete File**

- Operation ID: `delete_file_api_files__file_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `file_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/files/{file_id}/download`

**Download File**

- Operation ID: `download_file_api_files__file_id__download_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `file_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/files/{file_id}/view`

**View File**

Stream file with inline disposition for in-browser image/PDF/text preview.

- Operation ID: `view_file_api_files__file_id__view_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `file_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/v1/files`

**Upload File**

- Operation ID: `upload_file_api_v1_files_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `multipart/form-data`

Schema: `Body_upload_file_api_v1_files_post`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `file` | string | required |  |
| `workspace_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## health

### `GET /api/health`

**Health**

Liveness probe — verifies process responsiveness; does NOT query dependencies.

- Operation ID: `health_api_health_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |

---

### `GET /api/readyz`

**Readyz**

Readiness probe — returns 503 while required dependencies or startup stages are incomplete.  Checks: - Lifecycle readiness (is_ready == True) - PostgreSQL connectivity & schema migration state (verify_schema_state) - Redis connectivity when configured

- Operation ID: `readyz_api_readyz_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---

### `GET /readyz`

**Readyz**

Readiness probe — returns 503 while required dependencies or startup stages are incomplete.  Checks: - Lifecycle readiness (is_ready == True) - PostgreSQL connectivity & schema migration state (verify_schema_state) - Redis connectivity when configured

- Operation ID: `readyz_readyz_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---


## help

### `GET /api/help/user-manual`

**User Manual**

Return the current user manual as Markdown for authenticated users.

- Operation ID: `user_manual_api_help_user_manual_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## integrations

### `GET /api/integrations/canonical-nodes`

**Get Canonical Nodes**

Returns canonical node contracts for all built-in nodes.

- Operation ID: `get_canonical_nodes_api_integrations_canonical_nodes_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/integrations/catalog`

**Get Catalog**

List or search the master integration catalog with rich multi-dimensional filters.

- Operation ID: `get_catalog_api_integrations_catalog_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `q` | query | no | string \| null | Fuzzy search across integrations |
| `category` | query | no | string \| null | Filter by category (CRM, ERP, Finance, AI, Database, Productivity, Developer, Storage) |
| `auth` | query | no | string \| null | Filter by authentication scheme (oauth2, api_key, basic, bearer) |
| `has_trigger` | query | no | boolean \| null | Filter by trigger availability |
| `has_search` | query | no | boolean \| null | Filter by search capability |
| `has_webhook` | query | no | boolean \| null | Filter by webhook availability |
| `connector_type` | query | no | string \| null | Filter by connector type (native, generated, openapi, http, mcp) |
| `certification` | query | no | string \| null | Filter by certification status |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/integrations/catalog/{integration_id}`

**Get Catalog Item**

Get single integration details from the catalog.

- Operation ID: `get_catalog_item_api_integrations_catalog__integration_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `integration_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/integrations/certification`

**Get Certifications**

Returns authoritative certification matrix and reconciled metrics for all active connectors (Phase 43).

- Operation ID: `get_certifications_api_integrations_certification_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/integrations/coverage`

**Get Coverage**

Returns coverage analysis across FlowSmith, n8n, Zapier, and Cyclr.

- Operation ID: `get_coverage_api_integrations_coverage_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/integrations/discovery`

**Get Discovery Overview**

Returns canonical multi-ecosystem application registry and discovery metrics.

- Operation ID: `get_discovery_overview_api_integrations_discovery_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## llm

### `GET /api/llm/credentials/{credential_id}/models`

**Get Credential Models**

Get discovered models associated with a saved credential.

- Operation ID: `get_credential_models_api_llm_credentials__credential_id__models_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `refresh` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/llm/credentials/{credential_id}/refresh-models`

**Refresh Credential Models**

Force-refresh and cache models associated with a saved credential.

- Operation ID: `refresh_credential_models_api_llm_credentials__credential_id__refresh_models_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `credential_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/llm/discover-models`

**Discover Models**

Fetch and normalize models for a provider with server-side caching.

- Operation ID: `discover_models_api_llm_discover_models_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ModelDiscoveryRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `provider_id` | string \| null |  |  |
| `provider` | string \| null |  |  |
| `variant` | string |  |  |
| `data` | map<any> |  |  |
| `credential_id` | string \| null |  |  |
| `refresh` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/llm/providers`

**List Providers**

List all registered LLM providers with metadata and search filtering.

- Operation ID: `list_providers_api_llm_providers_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `q` | query | no | string | Search query across name, alias, category, variant |
| `category` | query | no | string \| null | Filter by category |
| `status` | query | no | string \| null | Filter by support status |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/llm/providers/{provider_id}`

**Get Provider**

Retrieve detailed provider definition and static catalog.

- Operation ID: `get_provider_api_llm_providers__provider_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/llm/test-connection`

**Test Connection**

Test connection using ephemeral form data or an existing saved credential.

- Operation ID: `test_connection_api_llm_test_connection_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ConnectionTestRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `provider_id` | string \| null |  |  |
| `provider` | string \| null |  |  |
| `variant` | string |  |  |
| `data` | map<any> |  |  |
| `credential_id` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## mcp

### `GET /api/mcp/servers`

**List Mcp Servers**

- Operation ID: `list_mcp_servers_api_mcp_servers_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workspace_id` | query | yes | string |  |
| `include_disabled` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/mcp/servers`

**Create Mcp Server**

- Operation ID: `create_mcp_server_api_mcp_servers_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MCPServerCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workspace_id` | string | required |  |
| `name` | string | required |  |
| `endpoint` | string | required |  |
| `transport` | string |  |  |
| `auth_type` | string |  |  |
| `credential_id` | string \| null |  |  |
| `description` | string |  |  |
| `trust_level` | string |  |  |
| `allowed_tools` | array<string> |  |  |
| `denied_tools` | array<string> |  |  |
| `enabled` | boolean |  |  |
| `sandbox_backend` | string |  |  |
| `sandbox_image` | string \| null |  |  |
| `sandbox_workspace_mode` | string |  |  |
| `sandbox_workspace_path` | string \| null |  |  |
| `sandbox_network` | string |  |  |
| `sandbox_read_only` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/mcp/servers/{server_id}`

**Get Mcp Server**

- Operation ID: `get_mcp_server_api_mcp_servers__server_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `server_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/mcp/servers/{server_id}`

**Update Mcp Server**

- Operation ID: `update_mcp_server_api_mcp_servers__server_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `server_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MCPServerUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `endpoint` | string \| null |  |  |
| `transport` | string \| null |  |  |
| `auth_type` | string \| null |  |  |
| `credential_id` | string \| null |  |  |
| `description` | string \| null |  |  |
| `trust_level` | string \| null |  |  |
| `allowed_tools` | array<string> \| null |  |  |
| `denied_tools` | array<string> \| null |  |  |
| `enabled` | boolean \| null |  |  |
| `sandbox_backend` | string \| null |  |  |
| `sandbox_image` | string \| null |  |  |
| `sandbox_workspace_mode` | string \| null |  |  |
| `sandbox_workspace_path` | string \| null |  |  |
| `sandbox_network` | string \| null |  |  |
| `sandbox_read_only` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/mcp/servers/{server_id}`

**Delete Mcp Server**

- Operation ID: `delete_mcp_server_api_mcp_servers__server_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `server_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/mcp/servers/{server_id}/discover`

**Discover Mcp Server Tools**

- Operation ID: `discover_mcp_server_tools_api_mcp_servers__server_id__discover_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `server_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/mcp/servers/{server_id}/tools/{tool_id}`

**Update Mcp Tool**

- Operation ID: `update_mcp_tool_api_mcp_servers__server_id__tools__tool_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `server_id` | path | yes | string |  |
| `tool_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MCPToolUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `risk_class` | string \| null |  |  |
| `enabled` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## metrics

### `GET /api/metrics`

**Metrics Endpoint**

Prometheus text format. Authenticated (Phase 23/38 audit): the counters include per-route traffic volumes, which an attacker could use for recon. Scrapers authenticate with a service user token; see docs/monitoring.md.

- Operation ID: `metrics_endpoint_api_metrics_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## monitoring

### `GET /api/monitoring/dlq`

**Get Dead Letter Queue**

Return failed or poison executions for Dead Letter Queue inspection.

- Operation ID: `get_dead_letter_queue_api_monitoring_dlq_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/monitoring/dlq/{execution_id}/retry`

**Retry Dead Letter**

Requeue a Dead Letter Queue execution.

- Operation ID: `retry_dead_letter_api_monitoring_dlq__execution_id__retry_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `execution_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/monitoring/metrics`

**Get Metrics**

Return Prometheus-style metrics as JSON, scoped to the caller.

- Operation ID: `get_metrics_api_monitoring_metrics_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/monitoring/stats`

**Get Stats**

Return execution statistics, queue depth, and system health.

- Operation ID: `get_stats_api_monitoring_stats_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/monitoring/summary`

**Get Monitoring Summary**

Return comprehensive monitoring summary cards, error distribution, and activity metrics.

- Operation ID: `get_monitoring_summary_api_monitoring_summary_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | query | no | string \| null |  |
| `connector` | query | no | string \| null |  |
| `start_date` | query | no | string \| null |  |
| `end_date` | query | no | string \| null |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## nodes

### `GET /api/nodes`

**Get Nodes**

- Operation ID: `get_nodes_api_nodes_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/nodes/{node_type}/parameters`

**Get Node Parameters**

Return enriched parameter fields, operation metadata, and credentials requirements.

- Operation ID: `get_node_parameters_api_nodes__node_type__parameters_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `node_type` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/nodes/{node_type}/schema`

**Get Node Schema**

- Operation ID: `get_node_schema_api_nodes__node_type__schema_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `node_type` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## notifications

### `GET /api/notifications`

**List Notifications**

List error events relevant to current user with filtering.

- Operation ID: `list_notifications_api_notifications_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `severity` | query | no | string \| null |  |
| `category` | query | no | string \| null |  |
| `workflow_id` | query | no | string \| null |  |
| `status` | query | no | string \| null |  |
| `resolved` | query | no | boolean \| null |  |
| `limit` | query | no | integer |  |
| `offset` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/notifications/preferences`

**Get Preferences**

Retrieve current user's notification preferences.

- Operation ID: `get_preferences_api_notifications_preferences_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /api/notifications/preferences`

**Update Preferences**

Update notification preferences for current user.

- Operation ID: `update_preferences_api_notifications_preferences_put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `UpdatePreferencesRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `email_enabled` | boolean \| null |  |  |
| `notify_on_failure` | boolean \| null |  |  |
| `notify_on_auth_expired` | boolean \| null |  |  |
| `notify_on_rate_limit` | boolean \| null |  |  |
| `notify_on_warning` | boolean \| null |  |  |
| `cooldown_minutes` | integer \| null |  |  |
| `custom_email` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/notifications/stats`

**Get Notification Stats**

Summary counts for badges and dashboard widgets.

- Operation ID: `get_notification_stats_api_notifications_stats_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/notifications/test-email`

**Send Test Email**

Send a verification test email to current user using SMTP settings.

- Operation ID: `send_test_email_api_notifications_test_email_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/notifications/{event_id}`

**Get Notification Detail**

Retrieve full details of an error event.

- Operation ID: `get_notification_detail_api_notifications__event_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `event_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/notifications/{event_id}/acknowledge`

**Acknowledge Notification**

Mark an error notification as acknowledged.

- Operation ID: `acknowledge_notification_api_notifications__event_id__acknowledge_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `event_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/notifications/{event_id}/resolve`

**Resolve Notification**

Mark an error notification as resolved.

- Operation ID: `resolve_notification_api_notifications__event_id__resolve_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `event_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## oauth

### `GET /api/auth/{provider}/callback`

**Provider Callback**

OAuth callback: validate state, exchange the code, store the encrypted connection, then redirect back to the frontend.  On any failure the user is redirected to the frontend with the provider's failure marker so the UI can surface the error.

- Operation ID: `provider_callback_api_auth__provider__callback_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |
| `code` | query | no | string \| null |  |
| `state` | query | no | string \| null |  |
| `error` | query | no | string \| null |  |
| `error_description` | query | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/auth/{provider}/connect`

**Connect Provider**

Start the OAuth authorization flow.  Returns the authorize URL the frontend opens in a popup / new tab. The state is recorded server-side and bound to the user, and a short-lived HttpOnly cookie binds the callback to this browser.

- Operation ID: `connect_provider_api_auth__provider__connect_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (optional): `application/json`

Schema: `ConnectRequest \| null`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## provider-webhooks

### `GET /api/provider-webhooks`

**List Provider Webhooks**

- Operation ID: `list_provider_webhooks_api_provider_webhooks_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | query | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/provider-webhooks/register`

**Register Webhook**

- Operation ID: `register_webhook_api_provider_webhooks_register_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RegisterWebhookRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workflow_id` | string | required |  |
| `node_id` | string | required |  |
| `credential_id` | string | required |  |
| `config` | map<any> |  |  |
| `signing_secret` | string \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/provider-webhooks/{registration_id}`

**Unregister Webhook**

- Operation ID: `unregister_webhook_api_provider_webhooks__registration_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `registration_id` | path | yes | string |  |
| `force` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## rag

### `GET /api/rag/collections`

**Get Collections**

- Operation ID: `get_collections_api_rag_collections_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/rag/collections`

**Post Collection**

- Operation ID: `post_collection_api_rag_collections_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `CollectionCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `workspace_id` | string \| null |  |  |
| `description` | string |  |  |
| `embedding_model` | string |  |  |
| `metadata` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/rag/collections/{collection_id}`

**Get One**

- Operation ID: `get_one_api_rag_collections__collection_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/rag/collections/{collection_id}`

**Delete One**

- Operation ID: `delete_one_api_rag_collections__collection_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/rag/collections/{collection_id}/documents`

**Post Documents**

Ingest documents (idempotent by doc id: same id/content replaces).

- Operation ID: `post_documents_api_rag_collections__collection_id__documents_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `IngestRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `documents` | array<DocumentIn> | required |  |
| `chunk_size` | integer |  |  |
| `chunk_overlap` | integer |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/rag/collections/{collection_id}/documents/{document_id}`

**Remove Document**

- Operation ID: `remove_document_api_rag_collections__collection_id__documents__document_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `document_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/rag/collections/{collection_id}/documents/{document_id}/reindex`

**Post Reindex**

Replace one document's chunks atomically (idempotent upsert).

- Operation ID: `post_reindex_api_rag_collections__collection_id__documents__document_id__reindex_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `document_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ReindexRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `text` | string | required |  |
| `metadata` | map<any> \| null |  |  |
| `chunk_size` | integer |  |  |
| `chunk_overlap` | integer |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/rag/collections/{collection_id}/query`

**Post Query**

Scored retrieval with debugging telemetry (timings, threshold funnel) and citation-ready refs.

- Operation ID: `post_query_api_rag_collections__collection_id__query_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `RagQueryRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `query` | string | required |  |
| `top_k` | integer |  |  |
| `similarity_threshold` | number |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/rag/collections/{collection_id}/stats`

**Get Stats**

- Operation ID: `get_stats_api_rag_collections__collection_id__stats_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `collection_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/rag/status`

**Rag Status**

Report whether the optional semantic embedding stack is installed.

- Operation ID: `rag_status_api_rag_status_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## salesforce-triggers

### `POST /api/triggers/salesforce/{path}`

**Salesforce Outbound Message**

- Operation ID: `salesforce_outbound_message_api_triggers_salesforce__path__post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `path` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## saml

### `POST /api/auth/sso/saml/acs`

**Saml Acs**

- Operation ID: `saml_acs_api_auth_sso_saml_acs_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/x-www-form-urlencoded`

Schema: `Body_saml_acs_api_auth_sso_saml_acs_post`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `SAMLResponse` | string | required |  |
| `RelayState` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sso/saml/login`

**Saml Login**

- Operation ID: `saml_login_api_auth_sso_saml_login_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---

### `POST /api/auth/sso/saml/logout`

**Saml Logout**

- Operation ID: `saml_logout_api_auth_sso_saml_logout_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sso/saml/metadata`

**Saml Metadata**

- Operation ID: `saml_metadata_api_auth_sso_saml_metadata_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---

### `GET /api/auth/sso/saml/slo`

**Saml Slo**

- Operation ID: `saml_slo_api_auth_sso_saml_slo_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---

### `POST /api/auth/sso/saml/slo`

**Saml Slo**

- Operation ID: `saml_slo_api_auth_sso_saml_slo_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |

---


## scim

### `GET /scim/v2/Groups`

**List Groups**

- Operation ID: `list_groups_scim_v2_Groups_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `filter` | query | no | string \| null |  |
| `startIndex` | query | no | integer |  |
| `count` | query | no | integer |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /scim/v2/Groups`

**Create Group**

- Operation ID: `create_group_scim_v2_Groups_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/Groups/{group_id}`

**Get Group**

- Operation ID: `get_group_scim_v2_Groups__group_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `group_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /scim/v2/Groups/{group_id}`

**Replace Group**

- Operation ID: `replace_group_scim_v2_Groups__group_id__put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `group_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /scim/v2/Groups/{group_id}`

**Patch Group**

- Operation ID: `patch_group_scim_v2_Groups__group_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `group_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /scim/v2/Groups/{group_id}`

**Delete Group**

- Operation ID: `delete_group_scim_v2_Groups__group_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `group_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `204` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/ResourceTypes`

**Resource Types**

- Operation ID: `resource_types_scim_v2_ResourceTypes_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/Schemas`

**Schemas**

- Operation ID: `schemas_scim_v2_Schemas_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/ServiceProviderConfig`

**Service Provider Config**

- Operation ID: `service_provider_config_scim_v2_ServiceProviderConfig_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/Users`

**List Users**

- Operation ID: `list_users_scim_v2_Users_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `filter` | query | no | string \| null |  |
| `startIndex` | query | no | integer |  |
| `count` | query | no | integer |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /scim/v2/Users`

**Create User**

- Operation ID: `create_user_scim_v2_Users_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /scim/v2/Users/{user_id}`

**Get User**

- Operation ID: `get_user_scim_v2_Users__user_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `user_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /scim/v2/Users/{user_id}`

**Replace User**

- Operation ID: `replace_user_scim_v2_Users__user_id__put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `user_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /scim/v2/Users/{user_id}`

**Patch User**

- Operation ID: `patch_user_scim_v2_Users__user_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `user_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /scim/v2/Users/{user_id}`

**Delete User**

- Operation ID: `delete_user_scim_v2_Users__user_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `user_id` | path | yes | string |  |
| `Authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `204` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## sso

### `POST /api/auth/sso/exchange`

**Exchange Sso Code**

Redeem a one-time SSO code bound to this browser's HttpOnly cookie.

- Operation ID: `exchange_sso_code_api_auth_sso_exchange_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

**Request body** (required): `application/json`

Schema: `SsoExchangeRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `code` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sso/providers`

**List Sso Providers**

List configured SSO providers available for login.

- Operation ID: `list_sso_providers_api_auth_sso_providers_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |

---

### `GET /api/auth/sso/{provider}/callback`

**Sso Callback**

Handle OAuth2/OIDC code callback, find or provision user, and issue Flowsmith JWT.

- Operation ID: `sso_callback_api_auth_sso__provider__callback_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |
| `code` | query | yes | string | Authorization code from provider |
| `state` | query | yes | string | CSRF state |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/auth/sso/{provider}/login`

**Sso Login**

Initiate SSO login and redirect to identity provider.

- Operation ID: `sso_login_api_auth_sso__provider__login_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `provider` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## untagged

### `GET /api/apikeys`

**List Apikeys**

List user's API keys.

- Operation ID: `list_apikeys_api_apikeys_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/apikeys`

**Create Apikey**

Create a new API key. Returns the raw key once.

- Operation ID: `create_apikey_api_apikeys_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `APIKeyCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/apikeys/{key_id}`

**Revoke Apikey**

Revoke (deactivate) an API key.

- Operation ID: `revoke_apikey_api_apikeys__key_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `key_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/environments`

**Create Env**

Create or update an environment variable.

- Operation ID: `create_env_api_environments_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `EnvironmentCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `workspace_id` | string | required |  |
| `key` | string | required |  |
| `value` | string | required |  |
| `is_secret` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/environments/{env_id}`

**Delete Env**

Delete an environment variable.

- Operation ID: `delete_env_api_environments__env_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `env_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/environments/{workspace_id}`

**List Env**

List environment variables for a workspace.  Secret values are masked; non-secret values decrypt at rest and are readable by workspace members (spec 12: secrets are never exposed).

- Operation ID: `list_env_api_environments__workspace_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workspace_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/mcp/call`

**Call Mcp Tool**

Execute an MCP tool.

- Operation ID: `call_mcp_tool_api_mcp_call_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MCPToolCall`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `arguments` | map<any> |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/mcp/prompts`

**List Mcp Prompts**

Prompt library: reusable agent prompts with argument placeholders.

- Operation ID: `list_mcp_prompts_api_mcp_prompts_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/mcp/resources`

**List Mcp Resources**

Workflows exposed as MCP resources (uri: workflow://{id}).

- Operation ID: `list_mcp_resources_api_mcp_resources_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/mcp/resources/workflow/{workflow_id}`

**Read Mcp Resource**

- Operation ID: `read_mcp_resource_api_mcp_resources_workflow__workflow_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/mcp/tools`

**List Mcp Tools**

List available MCP tools (account export tools included).

- Operation ID: `list_mcp_tools_api_mcp_tools_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/organizations`

**List Organizations**

List organizations the user belongs to or that are public.

- Operation ID: `list_organizations_api_organizations_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/organizations`

**Create Organization**

Create a new organization. Creator becomes the founder.

- Operation ID: `create_organization_api_organizations_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `OrganizationCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `description` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/organizations/{org_id}`

**Get Organization**

Get organization details.

- Operation ID: `get_organization_api_organizations__org_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/organizations/{org_id}`

**Update Organization**

Update organization settings (founder only).

- Operation ID: `update_organization_api_organizations__org_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `OrganizationUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `description` | string \| null |  |  |
| `is_public` | boolean \| null |  |  |
| `require_mfa` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/organizations/{org_id}`

**Delete Organization**

Delete an organization (founder only).  Refuses to delete while its workspaces still contain workflows: those rows own credentials, versions, and execution history that must not be destroyed implicitly. Empty workspaces and memberships are cleaned up with the organization.

- Operation ID: `delete_organization_api_organizations__org_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/organizations/{org_id}/members`

**List Members**

List organization members (members only; 404 hides existence).

- Operation ID: `list_members_api_organizations__org_id__members_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/organizations/{org_id}/members`

**Add Member**

Add a member to the organization (founder/admin only).

- Operation ID: `add_member_api_organizations__org_id__members_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `MemberAdd`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `user_id` | integer | required |  |
| `role` | string |  |  |
| `permission` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/organizations/{org_id}/members/{member_user_id}`

**Remove Member**

Remove a member from the organization (founder/admin only).

- Operation ID: `remove_member_api_organizations__org_id__members__member_user_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `org_id` | path | yes | string |  |
| `member_user_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/templates`

**List Templates**

List the user's own templates plus the built-in template library.

- Operation ID: `list_templates_api_templates_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/templates`

**Create Template**

Create a workflow template.

- Operation ID: `create_template_api_templates_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `TemplateCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `description` | string |  |  |
| `category` | string |  |  |
| `workflow_data` | map<any> | required |  |
| `is_public` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/templates/{template_id}`

**Get Template**

Preview a template (read-only).

- Operation ID: `get_template_api_templates__template_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `template_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/templates/{template_id}`

**Update Template**

Update template metadata (creator only).

- Operation ID: `update_template_api_templates__template_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `template_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `TemplateUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `description` | string \| null |  |  |
| `category` | string \| null |  |  |
| `is_public` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/templates/{template_id}`

**Delete Template**

Delete a template (creator only).

- Operation ID: `delete_template_api_templates__template_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `template_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/templates/{template_id}/use`

**Use Template**

Get template data and increment use count.

- Operation ID: `use_template_api_templates__template_id__use_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `template_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/promote`

**Promote Workflow**

Enterprise Workflow Promotion (Phase 15): promote workflow across Dev/Test/Staging/Prod with snapshot and audit.

- Operation ID: `promote_workflow_api_workflows__workflow_id__promote_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowPromoteRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `target_environment` | string | required |  |
| `notes` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workspaces`

**List Workspaces**

List workspaces the user has access to.

- Operation ID: `list_workspaces_api_workspaces_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workspaces`

**Create Workspace**

Create a new workspace within an organization.

- Operation ID: `create_workspace_api_workspaces_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkspaceCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string | required |  |
| `organization_id` | string | required |  |
| `description` | string |  |  |
| `is_private` | boolean |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workspaces/{ws_id}`

**Get Workspace**

Get workspace details.

- Operation ID: `get_workspace_api_workspaces__ws_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/workspaces/{ws_id}`

**Update Workspace**

Update workspace settings (owner only).

- Operation ID: `update_workspace_api_workspaces__ws_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkspaceUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `description` | string \| null |  |  |
| `is_private` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/workspaces/{ws_id}`

**Delete Workspace**

Delete a workspace (owner only). Cannot delete if workflows exist.

- Operation ID: `delete_workspace_api_workspaces__ws_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workspaces/{ws_id}/members`

**List Ws Members**

List workspace members (members only; 404 hides existence).

- Operation ID: `list_ws_members_api_workspaces__ws_id__members_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workspaces/{ws_id}/members`

**Add Ws Member**

Add a member to the workspace (owner/admin only).

- Operation ID: `add_ws_member_api_workspaces__ws_id__members_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WSMemberAdd`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `user_id` | integer | required |  |
| `role` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/workspaces/{ws_id}/members/{member_user_id}`

**Remove Ws Member**

Remove a member from the workspace (owner only).

- Operation ID: `remove_ws_member_api_workspaces__ws_id__members__member_user_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `member_user_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workspaces/{ws_id}/workflows`

**List Workspace Workflows**

List workflows in a workspace.

- Operation ID: `list_workspace_workflows_api_workspaces__ws_id__workflows_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `ws_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## users

### `GET /api/users`

**List Users**

- Operation ID: `list_users_api_users_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `limit` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/users/{user_id}`

**Update User**

- Operation ID: `update_user_api_users__user_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `user_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `UserUpdateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `role` | string \| null |  |  |
| `active` | boolean \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## webhooks

### `GET /api/webhooks/chat/{slug}`

**Chat Definition**

Public chat info (title + greeting) for rendering.

- Operation ID: `chat_definition_api_webhooks_chat__slug__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `slug` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/webhooks/chat/{slug}`

**Chat Message**

Public chat round-trip: run the workflow, wait, answer the reply.

- Operation ID: `chat_message_api_webhooks_chat__slug__post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `slug` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/webhooks/deliveries`

**List Deliveries**

Authenticated endpoint to list this user's webhook deliveries with pagination.

- Operation ID: `list_deliveries_api_webhooks_deliveries_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | query | no | string \| null |  |
| `node_id` | query | no | string \| null |  |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/webhooks/form/{slug}`

**Form Definition**

Public form definition (title + fields) for rendering.

- Operation ID: `form_definition_api_webhooks_form__slug__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `slug` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/webhooks/form/{slug}`

**Form Submit**

Public form submission: validate fields, queue an execution, 202.

- Operation ID: `form_submit_api_webhooks_form__slug__post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `slug` | path | yes | string |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/webhooks/{path}`

**Webhook Receive**

- Operation ID: `webhook_receive_api_webhooks__path__post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `path` | path | yes | string |  |
| `respond` | query | no | boolean |  |
| `wait_seconds` | query | no | number |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---


## workflow-api

### `POST /api/w/{workflow_id}/execute`

**Execute Workflow Api**

- Operation ID: `execute_workflow_api_api_w__workflow_id__execute_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `mode` | query | no | string |  |
| `wait_seconds` | query | no | number |  |
| `x-api-key` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## workflow-tests

### `GET /api/workflows/{workflow_id}/tests`

**List Tests**

- Operation ID: `list_tests_api_workflows__workflow_id__tests_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/tests`

**Create Test**

- Operation ID: `create_test_api_workflows__workflow_id__tests_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowTestCreate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string |  |  |
| `test_data` | object |  |  |
| `mocks` | array<map<any>> \| null |  |  |
| `assertions` | array<map<any>> \| null |  |  |
| `expected_outputs` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/tests/{test_id}`

**Get Test**

- Operation ID: `get_test_api_workflows__workflow_id__tests__test_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `test_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/workflows/{workflow_id}/tests/{test_id}`

**Update Test**

- Operation ID: `update_test_api_workflows__workflow_id__tests__test_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `test_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `WorkflowTestUpdate`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `name` | string \| null |  |  |
| `test_data` | object |  |  |
| `mocks` | array<map<any>> \| null |  |  |
| `assertions` | array<map<any>> \| null |  |  |
| `expected_outputs` | map<any> \| null |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/workflows/{workflow_id}/tests/{test_id}`

**Delete Test**

- Operation ID: `delete_test_api_workflows__workflow_id__tests__test_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `test_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/tests/{test_id}/run`

**Run Test**

Execute the workflow against this test's spec.  Mock mode is enforced by the runtime: matched outbound calls answer locally, unmatched ones are blocked — production systems are never contacted during a test run.

- Operation ID: `run_test_api_workflows__workflow_id__tests__test_id__run_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `test_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `202` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---


## workflows

### `GET /api/workflows`

**List Workflows**

- Operation ID: `list_workflows_api_workflows_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `page` | query | no | integer |  |
| `pageSize` | query | no | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows`

**Create Workflow**

- Operation ID: `create_workflow_api_workflows_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/import`

**Import Workflow**

Import a workflow from the export envelope, a native document, or a standard workflow JSON export (best-effort conversion of supported node types).  A fresh workflow id is generated when the source id is missing or already taken, so re-importing never clobbers an existing workflow. Always creates the workflow in Draft / Inactive status without active triggers.

- Operation ID: `import_workflow_api_workflows_import_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}`

**Get Workflow Endpoint**

- Operation ID: `get_workflow_endpoint_api_workflows__workflow_id__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PUT /api/workflows/{workflow_id}`

**Update Workflow**

- Operation ID: `update_workflow_api_workflows__workflow_id__put`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/workflows/{workflow_id}`

**Delete Workflow**

Soft-delete a workflow (owner only).  The row is marked `deleted_at` and deactivated so it vanishes from every access path, but the record (plus versions and execution history) stays in the database for auditability — executions store their own workflow snapshot, so history remains inspectable by the owner. Shares are removed (they grant access to a dead workflow; the share schema cascades on delete). Trigger registrations are reconciled by sync_webhooks. The audit trail records the delete.

- Operation ID: `delete_workflow_api_workflows__workflow_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `204` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/activation-history`

**Get Activation History**

Retrieve activation and deactivation timeline events for this workflow.

- Operation ID: `get_activation_history_api_workflows__workflow_id__activation_history_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/workflows/{workflow_id}/active`

**Set Active**

- Operation ID: `set_active_api_workflows__workflow_id__active_patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/auth-state`

**Get Workflow Auth State**

Get live stored authentication credentials/status for a workflow.

- Operation ID: `get_workflow_auth_state_api_workflows__workflow_id__auth_state_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `provider` | query | no | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/auth-state/refresh`

**Refresh Workflow Auth State**

Manually trigger token refresh for a workflow provider using stored refresh token.

- Operation ID: `refresh_workflow_auth_state_api_workflows__workflow_id__auth_state_refresh_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `provider` | query | no | string |  |
| `force` | query | no | boolean |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/duplicate`

**Duplicate Workflow**

Safely duplicate a workflow.  Copies the complete workflow design: - Nodes, edges, layout, positions, viewport - Node configurations, mappings, expressions, error handling, settings - Generates a fresh unique workflow ID - Names the duplicate '{original_name} (Copy)' - Strictly excludes credentials, secrets, tokens, passwords, and auth headers - Strictly excludes active execution IDs, runtime states, pending jobs, and history - Regenerates webhook and trigger paths to guarantee uniqueness and entropy - Enforces Draft / Inactive lifecycle state (active = False, status = 'draft') - Never triggers or registers active schedules or executions

- Operation ID: `duplicate_workflow_api_workflows__workflow_id__duplicate_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/export`

**Export Workflow**

Export a workflow as a portable JSON document (native format).

- Operation ID: `export_workflow_api_workflows__workflow_id__export_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/expression-context`

**Expression Context**

Autocomplete context for the expression editor (Phase 40).  Exposes variable metadata and node names — NEVER secret values. Env var keys are included only when the workflow belongs to a workspace the user can read.

- Operation ID: `expression_context_api_workflows__workflow_id__expression_context_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/workflows/{workflow_id}/pinned`

**Set Pinned**

- Operation ID: `set_pinned_api_workflows__workflow_id__pinned_patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/preview-expression`

**Preview Expression**

Resolve one expression against the latest upstream context.  Returns the resolved value + detected type; ``missing`` is True when the expression still contains unresolved {{ ... }} placeholders after resolution (i.e. a referenced field doesn't exist upstream). Secret env values are never included in the preview context.

- Operation ID: `preview_expression_api_workflows__workflow_id__preview_expression_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `PreviewExpressionRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `expression` | string | required |  |
| `node_id` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/rollback`

**Rollback Workflow**

Rollback workflow to a previous version.

- Operation ID: `rollback_workflow_api_workflows__workflow_id__rollback_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `map<any>`

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/shares`

**List Shares**

- Operation ID: `list_shares_api_workflows__workflow_id__shares_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `POST /api/workflows/{workflow_id}/shares`

**Share Workflow**

- Operation ID: `share_workflow_api_workflows__workflow_id__shares_post`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ShareRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `email` | string | required |  |
| `permission` | string |  |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `201` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `PATCH /api/workflows/{workflow_id}/shares/{share_user_id}`

**Update Share**

- Operation ID: `update_share_api_workflows__workflow_id__shares__share_user_id__patch`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `share_user_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

**Request body** (required): `application/json`

Schema: `ShareUpdateRequest`

| Field | Type | Flags | Description |
| :--- | :--- | :--- | :--- |
| `permission` | string | required |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `DELETE /api/workflows/{workflow_id}/shares/{share_user_id}`

**Unshare Workflow**

- Operation ID: `unshare_workflow_api_workflows__workflow_id__shares__share_user_id__delete`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `share_user_id` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `204` | Successful Response | `object` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/upstream-fields`

**Upstream Fields**

Typed, flattened output fields of every upstream node (Phase 5).  Reads the most recent execution that produced results for this workflow and flattens the first main-output item per upstream node.

- Operation ID: `upstream_fields_api_workflows__workflow_id__upstream_fields_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `node_id` | query | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/versions`

**List Versions**

List all workflow versions with metadata.

- Operation ID: `list_versions_api_workflows__workflow_id__versions_get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---

### `GET /api/workflows/{workflow_id}/versions/{version_num}`

**Get Version**

Fetch full snapshot data for a specific workflow version.

- Operation ID: `get_version_api_workflows__workflow_id__versions__version_num__get`
- Auth: see [API_GUIDE.md](API_GUIDE.md#2-authentication--authorization)

| Parameter | In | Required | Type | Description |
| :--- | :--- | :---: | :--- | :--- |
| `workflow_id` | path | yes | string |  |
| `version_num` | path | yes | integer |  |
| `authorization` | header | no | string \| null |  |
| `x-authorization` | header | no | string \| null |  |

| Status | Description | Schema |
| :--- | :--- | :--- |
| `200` | Successful Response | `map<any>` |
| `422` | Validation Error | `HTTPValidationError` |

---
