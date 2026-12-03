"""Native AI parity nodes for catalog-only keys.

Implements two catalog candidates that need real model calls:

* ``ai_transform`` - transform, extract, or classify workflow items with an
  LLM prompt, optionally enforcing a small JSON-Schema contract.
* ``message_an_agent`` - send a message into an existing AI-agent session and
  return the reply.  Sessions are the same ``SessionMemoryManager`` stores the
  ``ai_agent`` node uses, so a workflow can hand a conversation to an agent and
  keep talking to it later.

Both nodes require an ``llm`` credential.  They route through the existing
``app.ai.client.chat_completion`` provider/service path (the same one used by
the ``ai`` and ``ai_agent`` nodes) - there is no direct HTTP and no
built-in/offline LLM fallback.  A missing credential or provider failure is a
typed ``NodeExecutionError``, never a fabricated success.

Importing this module does not mutate the global registry.  Registration is
opt-in so import order never changes catalog visibility by accident::

    from app.nodes.parity_ai import register_parity_ai_nodes
    register_parity_ai_nodes()
"""

from __future__ import annotations

import asyncio
import json
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from app.ai.client import LLMError, chat_completion
from app.ai.memory import get_memory_manager
from app.engine.errors import NodeExecutionError
from app.engine.node_base import NON_IDEMPOTENT, BaseNode, NodeContext, NodeResult

_MISSING = object()

# Shared operation/field declarations. Keeping these at module scope means the
# class body only carries the small per-operation differences.
_TRANSFORM_COMMON_FIELDS = [
    "prompt",
    "system_message",
    "input_field",
    "input_fields",
    "output_field",
    "preserve_input",
    "merge_result",
    "provider",
    "model",
    "temperature",
    "max_tokens",
    "concurrency",
]
_MESSAGE_FIELDS = [
    "agent_id",
    "session_id",
    "message",
    "system_message",
    "memory_type",
    "max_history",
    "reset_session",
    "persist",
    "response_format",
    "provider",
    "model",
    "temperature",
    "max_tokens",
]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _fail(node_type: str, code: str, message: str, *, retryable: bool = False) -> NodeExecutionError:
    return NodeExecutionError(
        message, code=code, node_id=node_type, retryable=retryable
    )


def _llm_credential(ctx: NodeContext | None, node_type: str) -> dict[str, Any]:
    """Return a mutable copy of the node's ``llm`` credential.

    The credential resolver normally hands nodes a decrypted dict, but tests
    and custom resolvers may pass an ``LLMCredential`` model.  Accept both and
    fail closed for anything else instead of letting a broken credential turn
    into an opaque provider error.
    """
    credentials = getattr(ctx, "credentials", None) or {}
    raw = credentials.get("llm")
    if not raw:
        raise _fail(
            node_type,
            "CREDENTIALS_REQUIRED",
            f"The {node_type} node requires a configured 'llm' credential. "
            "Built-in/offline LLM fallback is not available.",
        )
    if isinstance(raw, BaseModel):
        return raw.model_dump()
    if isinstance(raw, dict):
        return dict(raw)
    raise _fail(
        node_type,
        "CREDENTIALS_INVALID",
        f"The {node_type} node received a malformed 'llm' credential.",
    )


def _apply_model_overrides(
    credential: dict[str, Any], *, provider: str, model: str
) -> dict[str, Any]:
    """Mirror the model/provider precedence used by the AI and AI Agent nodes."""
    if provider:
        credential["provider"] = provider
    if model:
        credential["model"] = model
    elif credential.get("selected_model"):
        credential["model"] = credential["selected_model"]
    return credential


def _model_name(credential: dict[str, Any]) -> str:
    return str(
        credential.get("model")
        or credential.get("selected_model")
        or credential.get("default_model")
        or ""
    )


def _get_path(value: Any, path: str) -> Any:
    """Resolve a dotted path, returning ``_MISSING`` when a segment is absent."""
    if not path:
        return value
    current: Any = value
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def _set_path(target: dict[str, Any], path: str, value: Any) -> None:
    parts = [part for part in path.split(".") if part]
    if not parts:
        return
    current = target
    for part in parts[:-1]:
        child = current.get(part)
        if not isinstance(child, dict):
            child = {}
            current[part] = child
        current = child
    current[parts[-1]] = value


def _item_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {"value": value}


def _text_for_model(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=False, default=str)


def _strip_code_fence(text: str) -> str:
    cleaned = text.strip()
    if not cleaned.startswith("```"):
        return cleaned
    lines = cleaned.splitlines()
    if lines and lines[0].startswith("```"):
        lines = lines[1:]
    if lines and lines[-1].strip().startswith("```"):
        lines = lines[:-1]
    return "\n".join(lines).strip()


def _parse_json_content(text: str) -> Any:
    """Parse a model JSON reply, tolerating a markdown fence or short prose."""
    cleaned = _strip_code_fence(text)
    try:
        return json.loads(cleaned)
    except (ValueError, TypeError):
        pass
    for opener, closer in (("{", "}"), ("[", "]")):
        start = cleaned.find(opener)
        if start == -1:
            continue
        end = cleaned.rfind(closer)
        if end <= start:
            continue
        try:
            return json.loads(cleaned[start : end + 1])
        except (ValueError, TypeError):
            continue
    raise ValueError("response did not contain parseable JSON")


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "number": (int, float),
    "integer": (int,),
    "boolean": (bool,),
}


def _validate_schema_contract(
    value: Any, schema: dict[str, Any], *, node_type: str, context: str
) -> None:
    """Enforce the small JSON-Schema subset this node advertises in its prompt.

    Full JSON Schema validation would need a new dependency.  The contract we
    promise is deliberately narrow: top-level type, required object keys, and
    the declared scalar type of present properties.  Anything else is passed
    through untouched, but the prompt still shows the complete schema.
    """
    if not schema:
        return
    expected = schema.get("type")
    if isinstance(expected, str):
        python_types = _JSON_TYPES.get(expected)
        if python_types is not None:
            valid = isinstance(value, python_types)
            # bool is an int subclass in Python; JSON Schema treats them apart.
            if expected in ("number", "integer") and isinstance(value, bool):
                valid = False
            if not valid:
                raise _fail(
                    node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    f"AI transform expected a JSON {expected} for {context}, "
                    f"got {type(value).__name__}.",
                )
    if not isinstance(value, dict):
        return
    required = schema.get("required")
    if isinstance(required, list):
        missing = [key for key in required if key not in value]
        if missing:
            raise _fail(
                node_type,
                "AI_TRANSFORM_INVALID_OUTPUT",
                f"AI transform response for {context} is missing required "
                f"field(s): {', '.join(str(k) for k in missing)}.",
            )
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return
    for key, prop in properties.items():
        if key not in value or not isinstance(prop, dict):
            continue
        prop_type = prop.get("type")
        python_types = _JSON_TYPES.get(prop_type) if isinstance(prop_type, str) else None
        if python_types is None:
            continue
        valid = isinstance(value[key], python_types)
        if prop_type in ("number", "integer") and isinstance(value[key], bool):
            valid = False
        if not valid:
            raise _fail(
                node_type,
                "AI_TRANSFORM_INVALID_OUTPUT",
                f"AI transform field '{key}' for {context} must be a JSON "
                f"{prop_type}.",
            )


def _llm_error(node_type: str, exc: LLMError) -> NodeExecutionError:
    return NodeExecutionError(
        exc.message or str(exc),
        code=getattr(exc, "code", None) or "LLM_ERROR",
        node_id=node_type,
        retryable=False,
    )


# ---------------------------------------------------------------------------
# ai_transform
# ---------------------------------------------------------------------------


class AITransformParams(BaseModel):
    operation: Literal["transform", "extract", "classify", "execute"] = Field(
        default="transform",
        description=(
            "transform rewrites each item, extract returns a JSON object per "
            "item, classify returns one of the supplied categories. 'execute' "
            "is accepted as a catalog alias for transform."
        ),
    )
    prompt: str = Field(
        min_length=1,
        description="Instruction for the model ({{ }} expressions supported).",
    )
    system_message: str = Field(
        default="", description="Optional system prompt overriding the built-in one."
    )
    input_field: str = Field(
        default="",
        description=(
            "Dotted path to the value sent to the model. Empty sends the whole "
            "item as JSON."
        ),
    )
    input_fields: list[str] = Field(
        default_factory=list,
        description=(
            "Optional list of dotted paths sent as one object per item. Takes "
            "precedence over input_field; every listed field must exist."
        ),
    )
    output_field: str = Field(
        default="output",
        min_length=1,
        description="Field (dotted path) that receives the model result.",
    )
    output_format: Literal["text", "json"] = Field(
        default="text",
        description="text keeps the model reply; json parses it into the item.",
    )
    output_schema: dict[str, Any] = Field(
        default_factory=dict,
        description=(
            "Optional JSON Schema shown to the model and used for a narrow "
            "top-level contract check (type, required keys, scalar field types)."
        ),
    )
    categories: list[str] = Field(
        default_factory=list,
        description="Allowed labels for the classify operation.",
    )
    preserve_input: bool = Field(
        default=True, description="Keep the incoming item fields in the output item."
    )
    merge_result: bool = Field(
        default=False,
        description=(
            "Merge a JSON object result into the output item instead of writing "
            "it under output_field. Requires an object result."
        ),
    )
    provider: str = Field(
        default="", description="Optional provider override (e.g. openai, anthropic)."
    )
    model: str = Field(default="", description="Optional model override.")
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2000, ge=1, le=32000)
    concurrency: int = Field(
        default=1,
        ge=1,
        le=20,
        description="How many items may call the model at the same time.",
    )

    @model_validator(mode="after")
    def _normalize_contract(self) -> "AITransformParams":
        if self.operation == "classify" and not self.categories:
            raise ValueError("classify requires at least one entry in categories")
        if self.operation in ("extract", "classify"):
            # Extract/classify are JSON by definition; ignoring a text request
            # would make the configured output format lie.
            self.output_format = "json"
        return self


class AITransformNode(BaseNode[AITransformParams]):
    node_type = "ai_transform"
    display_name = "AI Transform"
    version = 1
    description = (
        "Transform, extract, or classify items with an LLM prompt using the "
        "configured LLM credential."
    )
    category = "AI"
    icon = "ai"
    parameters_schema = AITransformParams
    credential_types = ["llm"]
    idempotency = NON_IDEMPOTENT
    operations: dict[str, dict[str, Any]] = {
        "transform": {
            "display_name": "Transform",
            "description": "Rewrite each item with the model instruction.",
            "properties": [
                *_TRANSFORM_COMMON_FIELDS,
                "output_format",
                "output_schema",
            ],
            "required": ["prompt"],
            "idempotency": NON_IDEMPOTENT,
            "retryable": False,
            "output_preview": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Input items with the transformed value written to output_field.",
            },
        },
        "extract": {
            "display_name": "Extract",
            "description": "Extract a JSON object from each item.",
            "properties": [*_TRANSFORM_COMMON_FIELDS, "output_schema"],
            "required": ["prompt"],
            "idempotency": NON_IDEMPOTENT,
            "retryable": False,
            "output_preview": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Input items with the extracted JSON object under output_field.",
            },
        },
        "classify": {
            "display_name": "Classify",
            "description": "Assign each item exactly one of the supplied categories.",
            "properties": [*_TRANSFORM_COMMON_FIELDS, "categories"],
            "required": ["prompt", "categories"],
            "idempotency": NON_IDEMPOTENT,
            "retryable": False,
            "output_preview": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Input items with the matched category under output_field.",
            },
        },
    }

    @staticmethod
    def _operation(params: AITransformParams) -> str:
        return "transform" if params.operation == "execute" else params.operation

    @staticmethod
    def _system_prompt(params: AITransformParams, operation: str) -> str:
        if params.system_message:
            return params.system_message
        if operation == "extract":
            return (
                "You extract structured data. Reply with a single JSON object "
                "that satisfies the requested schema and no markdown."
            )
        if operation == "classify":
            return (
                "You classify data. Reply with exactly one of the allowed "
                "labels and nothing else."
            )
        return (
            "You transform data. Follow the instruction and reply with the "
            "transformed value only."
        )

    @staticmethod
    def _user_prompt(
        params: AITransformParams,
        operation: str,
        source: Any,
        index: int,
        total: int,
    ) -> str:
        parts = [
            params.prompt.strip(),
            "",
            f"Input item {index + 1} of {total}:",
            _text_for_model(source),
        ]
        if operation == "classify":
            parts.extend(
                [
                    "",
                    "Allowed labels: " + ", ".join(params.categories),
                    "Return exactly one allowed label.",
                ]
            )
        elif operation == "extract":
            if params.output_schema:
                parts.extend(
                    [
                        "",
                        "Return a single JSON object matching this JSON Schema:",
                        json.dumps(params.output_schema, ensure_ascii=False),
                    ]
                )
            else:
                parts.append("")
                parts.append("Return a single JSON object and no prose.")
        elif params.output_format == "json":
            if params.output_schema:
                parts.extend(
                    [
                        "",
                        "Return valid JSON matching this JSON Schema:",
                        json.dumps(params.output_schema, ensure_ascii=False),
                    ]
                )
            else:
                parts.extend(["", "Return valid JSON only."])
        return "\n".join(parts)

    @staticmethod
    def _parse_classification(text: str, categories: list[str]) -> str:
        try:
            parsed = _parse_json_content(text)
        except ValueError:
            parsed = _strip_code_fence(text)
        label: Any = parsed
        if isinstance(parsed, dict):
            label = _MISSING
            for key in ("label", "category", "class", "classification", "result"):
                if isinstance(parsed.get(key), str):
                    label = parsed[key]
                    break
            if label is _MISSING:
                raise _fail(
                    AITransformNode.node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    "AI classify response must contain a label field.",
                )
        if not isinstance(label, str):
            raise _fail(
                AITransformNode.node_type,
                "AI_TRANSFORM_INVALID_OUTPUT",
                "AI classify response must be a label string.",
            )
        normalized = label.strip()
        for category in categories:
            if normalized.lower() == category.lower():
                return category
        raise _fail(
            AITransformNode.node_type,
            "AI_TRANSFORM_INVALID_OUTPUT",
            f"AI classify returned label '{normalized}', which is not one of "
            f"the allowed categories ({', '.join(categories)}).",
        )

    async def _transform_one(
        self,
        ctx: NodeContext | None,
        params: AITransformParams,
        operation: str,
        credential: dict[str, Any],
        item: Any,
        index: int,
        total: int,
    ) -> dict[str, Any]:
        if params.input_fields:
            selected: dict[str, Any] = {}
            for path in params.input_fields:
                value = _get_path(item, path)
                if value is _MISSING:
                    raise _fail(
                        self.node_type,
                        "AI_TRANSFORM_INPUT_MISSING",
                        f"Input item {index + 1} has no field '{path}'.",
                    )
                selected[path] = value
            source: Any = selected
        elif params.input_field:
            source = _get_path(item, params.input_field)
            if source is _MISSING:
                raise _fail(
                    self.node_type,
                    "AI_TRANSFORM_INPUT_MISSING",
                    f"Input item {index + 1} has no field '{params.input_field}'.",
                )
        else:
            source = item

        messages = [
            {"role": "system", "content": self._system_prompt(params, operation)},
            {
                "role": "user",
                "content": self._user_prompt(params, operation, source, index, total),
            },
        ]
        response_json = operation in ("extract", "classify") or (
            operation == "transform" and params.output_format == "json"
        )
        try:
            message = await chat_completion(
                credential,
                messages,
                temperature=params.temperature,
                response_json=response_json,
                http_client=getattr(ctx, "http_client", None) if ctx is not None else None,
                max_tokens=params.max_tokens,
            )
        except LLMError as exc:
            raise _llm_error(self.node_type, exc) from exc
        except NodeExecutionError:
            raise
        except Exception as exc:  # provider adapters can raise transport errors
            raise _fail(
                self.node_type,
                "AI_TRANSFORM_ERROR",
                f"AI transform request failed for item {index + 1}: {exc}",
                retryable=True,
            ) from exc

        content = message.get("content")
        if content is None or not str(content).strip():
            raise _fail(
                self.node_type,
                "AI_TRANSFORM_EMPTY_RESPONSE",
                f"AI transform returned an empty response for item {index + 1}.",
            )
        text = str(content)

        if operation == "classify":
            value: Any = self._parse_classification(text, params.categories)
        elif operation == "extract":
            try:
                value = _parse_json_content(text)
            except ValueError as exc:
                raise _fail(
                    self.node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    f"AI extract returned invalid JSON for item {index + 1}.",
                ) from exc
            if not isinstance(value, dict):
                raise _fail(
                    self.node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    f"AI extract must return a JSON object for item {index + 1}.",
                )
        elif params.output_format == "json":
            try:
                value = _parse_json_content(text)
            except ValueError as exc:
                raise _fail(
                    self.node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    f"AI transform returned invalid JSON for item {index + 1}.",
                ) from exc
        else:
            value = text.strip()

        if operation in ("extract", "classify") or params.output_format == "json":
            _validate_schema_contract(
                value,
                params.output_schema,
                node_type=self.node_type,
                context=f"item {index + 1}",
            )

        output_item = dict(_item_dict(item)) if params.preserve_input else {}
        if params.merge_result:
            if not isinstance(value, dict):
                raise _fail(
                    self.node_type,
                    "AI_TRANSFORM_INVALID_OUTPUT",
                    f"merge_result requires a JSON object result for item {index + 1}.",
                )
            output_item.update(value)
        else:
            _set_path(output_item, params.output_field, value)
        return output_item

    async def run(
        self,
        ctx: NodeContext | None,
        params: AITransformParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        credential = _apply_model_overrides(
            _llm_credential(ctx, self.node_type),
            provider=params.provider,
            model=params.model,
        )
        operation = self._operation(params)
        total = len(input_items)
        outputs: list[dict[str, Any]] = []

        # Preserve input order while allowing bounded parallel model calls.
        for start in range(0, total, params.concurrency):
            chunk = input_items[start : start + params.concurrency]
            results = await asyncio.gather(
                *[
                    self._transform_one(
                        ctx,
                        params,
                        operation,
                        credential,
                        item,
                        start + offset,
                        total,
                    )
                    for offset, item in enumerate(chunk)
                ]
            )
            outputs.extend(results)

        return NodeResult(
            output_items=outputs,
            metadata={
                "operation": operation,
                "model": _model_name(credential),
                "provider": credential.get("provider", ""),
                "input_count": total,
                "output_count": len(outputs),
            },
        )


# ---------------------------------------------------------------------------
# message_an_agent
# ---------------------------------------------------------------------------


class MessageAnAgentParams(BaseModel):
    operation: Literal["send", "execute"] = Field(
        default="send",
        description=(
            "Send the message to the agent/session. 'execute' is accepted as a "
            "catalog alias for send."
        ),
    )
    agent_id: str = Field(
        default="default",
        min_length=1,
        description=(
            "Existing AI agent/session identifier. This is the session id used "
            "by the AI Agent node; the workflow id scopes it automatically."
        ),
    )
    session_id: str = Field(
        default="",
        description=(
            "Optional explicit AI Agent-node session id. When set it takes "
            "precedence over agent_id for memory lookup and storage."
        ),
    )
    message: str = Field(
        default="",
        description=(
            "Message to send ({{ }} expressions supported). Empty falls back to "
            "the first input item's message/text/prompt field."
        ),
    )
    system_message: str = Field(
        default="", description="Optional agent/system instructions for this turn."
    )
    memory_type: Literal[
        "none", "window", "summary", "complete", "episodic", "entity", "scratchpad"
    ] = Field(
        default="window",
        description="Session memory tier read before the call and updated after it.",
    )
    max_history: int = Field(
        default=20,
        ge=0,
        le=100,
        description="Maximum history messages supplied to the model (0 keeps none).",
    )
    reset_session: bool = Field(
        default=False,
        description="Clear the existing agent/session memory before sending.",
    )
    persist: bool = Field(
        default=True,
        description="Persist the updated session memory to the memory service store.",
    )
    response_format: Literal["text", "json"] = Field(
        default="text", description="text returns the reply; json also parses it."
    )
    provider: str = Field(
        default="", description="Optional provider override (e.g. openai, anthropic)."
    )
    model: str = Field(default="", description="Optional model override.")
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_tokens: int = Field(default=2000, ge=1, le=32000)


class MessageAnAgentNode(BaseNode[MessageAnAgentParams]):
    node_type = "message_an_agent"
    display_name = "Message an Agent"
    version = 1
    description = (
        "Send a message to an existing AI agent/session and return the reply "
        "using the configured LLM credential."
    )
    category = "AI"
    icon = "ai_agent"
    parameters_schema = MessageAnAgentParams
    credential_types = ["llm"]
    idempotency = NON_IDEMPOTENT
    operations: dict[str, dict[str, Any]] = {
        "send": {
            "display_name": "Send Message",
            "description": "Send a message into an agent session and return the response.",
            "properties": _MESSAGE_FIELDS,
            "required": ["agent_id"],
            "idempotency": NON_IDEMPOTENT,
            "retryable": False,
            "output_preview": {
                "type": "object",
                "properties": {
                    "response": {"type": "string"},
                    "agent_id": {"type": "string"},
                    "session_id": {"type": "string"},
                },
            },
        },
    }

    @staticmethod
    def _effective_session_id(params: MessageAnAgentParams) -> str:
        return params.session_id.strip() or params.agent_id

    @staticmethod
    def _session_key(ctx: NodeContext | None, session_id: str) -> str:
        workflow_id = str(getattr(ctx, "workflow_id", "") or "")
        return f"{workflow_id}_{session_id}" if workflow_id else session_id

    @staticmethod
    def _resolve_message(
        params: MessageAnAgentParams,
        input_items: list[dict[str, Any]],
    ) -> str:
        if params.message.strip():
            return params.message.strip()
        if input_items:
            first = _item_dict(input_items[0])
            for key in ("message", "text", "prompt", "input"):
                value = first.get(key)
                if isinstance(value, str) and value.strip():
                    return value.strip()
            return _text_for_model(first)
        raise _fail(
            MessageAnAgentNode.node_type,
            "INVALID_INPUT",
            "The message_an_agent node needs a message or at least one input item.",
        )

    async def _load_history(
        self,
        mem_manager: Any,
        session_key: str,
        params: MessageAnAgentParams,
        message: str,
    ) -> list[dict[str, Any]]:
        if params.memory_type == "none":
            return []
        if params.memory_type == "window":
            memory = await mem_manager.get_working_memory(session_key)
            history = memory.get_messages()
        elif params.memory_type == "summary":
            memory = await mem_manager.get_summary_memory(session_key)
            history = memory.get_messages()
        elif params.memory_type == "episodic":
            episodic = await mem_manager.get_episodic_memory(session_key)
            recalled = await episodic.recall_relevant_memories(message, top_k=5)
            history = (
                [
                    {
                        "role": "system",
                        "content": "[Relevant Historical Memories]:\n"
                        + "\n- ".join(recalled),
                    }
                ]
                if recalled
                else []
            )
        elif params.memory_type == "entity":
            memory = await mem_manager.get_complete_memory(session_key)
            entities = memory.entities.get_all()
            history = []
            if entities:
                history.append(
                    {
                        "role": "system",
                        "content": "[Known Entities & Facts]:\n"
                        + "\n".join(f"- {key}: {value}" for key, value in entities.items()),
                    }
                )
            history.extend(memory.working.get_messages())
        elif params.memory_type == "scratchpad":
            memory = await mem_manager.get_complete_memory(session_key)
            notes = memory.scratchpad.list_notes()
            history = []
            if notes:
                history.append(
                    {
                        "role": "system",
                        "content": "[Working Scratchpad Notes]:\n"
                        + "\n".join(f"- {note['key']}: {note['content']}" for note in notes),
                    }
                )
            history.extend(memory.working.get_messages())
        else:  # complete
            memory = await mem_manager.get_complete_memory(session_key)
            history = []
            context = await memory.format_prompt_context(query=message)
            if context:
                history.append({"role": "system", "content": context})
            history.extend(memory.working.get_messages())
        if params.max_history and len(history) > params.max_history:
            history = history[-params.max_history :]
        return history

    async def _store_turn(
        self,
        mem_manager: Any,
        session_key: str,
        params: MessageAnAgentParams,
        user_message: str,
        assistant_message: str,
    ) -> None:
        if params.memory_type == "none":
            return
        if params.memory_type == "window":
            memory = await mem_manager.get_working_memory(session_key)
            memory.add_message("user", user_message)
            memory.add_message("assistant", assistant_message)
        elif params.memory_type == "summary":
            memory = await mem_manager.get_summary_memory(session_key)
            memory.add_message("user", user_message)
            memory.add_message("assistant", assistant_message)
        elif params.memory_type == "episodic":
            episodic = await mem_manager.get_episodic_memory(session_key)
            await episodic.store_memory(
                f"User: {user_message} | Agent: {assistant_message[:500]}"
            )
        elif params.memory_type == "entity":
            memory = await mem_manager.get_complete_memory(session_key)
            memory.entities.extract_from_text(user_message)
            memory.entities.extract_from_text(assistant_message)
            memory.working.add_message("user", user_message)
            memory.working.add_message("assistant", assistant_message)
        elif params.memory_type == "scratchpad":
            memory = await mem_manager.get_complete_memory(session_key)
            memory.scratchpad.add_note(
                f"User: {user_message[:200]} | Agent: {assistant_message[:300]}",
                tag="message_an_agent",
            )
            memory.working.add_message("user", user_message)
            memory.working.add_message("assistant", assistant_message)
        else:  # complete
            memory = await mem_manager.get_complete_memory(session_key)
            # No llm_func on purpose: the multi-tier store uses its deterministic
            # extractive summarizer instead of spending a second model call.
            await memory.record_turn(
                user_content=user_message,
                assistant_content=assistant_message,
            )
        if params.persist:
            await mem_manager.save_session_to_disk(session_key)

    async def run(
        self,
        ctx: NodeContext | None,
        params: MessageAnAgentParams,
        input_items: list[dict[str, Any]],
    ) -> NodeResult:
        credential = _apply_model_overrides(
            _llm_credential(ctx, self.node_type),
            provider=params.provider,
            model=params.model,
        )
        message = self._resolve_message(params, input_items)
        mem_manager = get_memory_manager()
        session_id = self._effective_session_id(params)
        session_key = self._session_key(ctx, session_id)

        if params.reset_session:
            await mem_manager.clear_session(session_key)

        history = await self._load_history(mem_manager, session_key, params, message)
        messages: list[dict[str, Any]] = []
        if params.system_message:
            messages.append({"role": "system", "content": params.system_message})
        messages.extend(history)
        messages.append({"role": "user", "content": message})

        try:
            reply = await chat_completion(
                credential,
                messages,
                temperature=params.temperature,
                response_json=params.response_format == "json",
                http_client=getattr(ctx, "http_client", None) if ctx is not None else None,
                max_tokens=params.max_tokens,
            )
        except LLMError as exc:
            raise _llm_error(self.node_type, exc) from exc
        except NodeExecutionError:
            raise
        except Exception as exc:  # provider adapters can raise transport errors
            raise _fail(
                self.node_type,
                "AI_AGENT_ERROR",
                f"Message an Agent request failed: {exc}",
                retryable=True,
            ) from exc

        content = reply.get("content")
        if content is None or not str(content).strip():
            raise _fail(
                self.node_type,
                "AI_AGENT_EMPTY_RESPONSE",
                "The agent/session returned an empty response.",
            )
        text = str(content)
        parsed: Any = None
        json_parse_error = False
        if params.response_format == "json":
            try:
                parsed = _parse_json_content(text)
            except ValueError:
                json_parse_error = True

        await self._store_turn(
            mem_manager, session_key, params, message, text
        )

        output: dict[str, Any] = {
            "response": parsed if parsed is not None else text,
            "text": text,
            "agent_id": params.agent_id,
            "session_id": session_id,
            "session_key": session_key,
            "model": _model_name(credential),
            "provider": credential.get("provider", ""),
            "memory_type": params.memory_type,
            "history_messages": len(history),
        }
        if parsed is not None:
            output["json"] = parsed
        if json_parse_error:
            output["json_parse_error"] = True

        return NodeResult(
            output_items=[output],
            metadata={
                "agent_id": params.agent_id,
                "session_id": session_id,
                "session_key": session_key,
                "model": _model_name(credential),
                "memory_type": params.memory_type,
                "history_messages": len(history),
            },
        )


# ---------------------------------------------------------------------------
# Registration
# ---------------------------------------------------------------------------


PARITY_AI_NODES: list[type[BaseNode]] = [
    AITransformNode,
    MessageAnAgentNode,
]


def register_parity_ai_nodes() -> list[type[BaseNode]]:
    """Add both native AI parity nodes to the global registry.

    Importing this module never mutates ``NODE_REGISTRY``.  The orchestrator
    (or a test) calls this once during startup.  Registration goes through the
    same ``register`` helper as built-in nodes so idempotency and ``node_type``
    are validated consistently, and repeated calls are safe.
    """
    from app.nodes.registry import register

    for node_class in PARITY_AI_NODES:
        register(node_class)
    return list(PARITY_AI_NODES)
