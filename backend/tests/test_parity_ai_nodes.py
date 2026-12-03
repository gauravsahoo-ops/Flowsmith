"""Native AI parity nodes (phase 34 workstream 13).

``ai_transform`` and ``message_an_agent`` route through the existing
``chat_completion`` service, so every test stubs that call and inspects the
credential/messages actually passed.  The session-memory tests use a fresh
``SessionMemoryManager`` rooted in ``tmp_path`` so they never read or write the
repository's runtime memory store.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.ai.client import LLMError
from app.ai.memory import SessionMemoryManager
from app.credentials.registry import LLMCredential
from app.engine.errors import NodeExecutionError
from app.engine.node_base import NodeContext
from app.nodes import parity_ai
from app.nodes.parity_ai import (
    PARITY_AI_NODES,
    AITransformNode,
    AITransformParams,
    MessageAnAgentNode,
    MessageAnAgentParams,
    register_parity_ai_nodes,
)
from app.nodes.registry import NODE_REGISTRY, _load_builtin_nodes

_load_builtin_nodes()
register_parity_ai_nodes()

FAKE_LLM = {
    "provider": "openai",
    "api_key": "sk-test",
    "base_url": "http://localhost:9/v1",
    "model": "fake-model",
}

CAPTURED: list[dict[str, Any]] = []


@pytest.fixture(scope="session", autouse=True)
def _pg_harness() -> None:
    """These tests never touch PostgreSQL."""


@pytest.fixture(autouse=True)
def _clean_db() -> None:
    """Override the shared DB cleanup fixture; nothing here uses PostgreSQL."""


@pytest.fixture(autouse=True)
def _memory_manager(tmp_path, monkeypatch) -> SessionMemoryManager:
    manager = SessionMemoryManager(persistence_dir=tmp_path / "ai_memory")
    monkeypatch.setattr(parity_ai, "get_memory_manager", lambda: manager)
    return manager


@pytest.fixture(autouse=True)
def _reset_capture() -> None:
    CAPTURED.clear()


def _ctx(
    credentials: dict[str, Any] | None = None,
    *,
    workflow_id: str = "wf_1",
) -> NodeContext:
    return NodeContext(
        execution_id="exec_1",
        workflow_id=workflow_id,
        node_id="node_1",
        logger=logging.getLogger("test.parity_ai"),
        http_client=httpx.AsyncClient(),
        credentials=credentials if credentials is not None else {},
    )


def _install_chat(monkeypatch, *responses: Any) -> None:
    queue = list(responses)

    async def fake_chat(credential, messages, **kwargs):
        CAPTURED.append(
            {
                "credential": dict(credential),
                "messages": [dict(message) for message in messages],
                "kwargs": dict(kwargs),
            }
        )
        if not queue:
            raise AssertionError("unexpected extra LLM call")
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(parity_ai, "chat_completion", fake_chat)


async def _run_transform(
    monkeypatch,
    responses: list[Any],
    items: list[dict[str, Any]],
    *,
    credentials: dict[str, Any] | None = None,
    **params: Any,
):
    _install_chat(monkeypatch, *responses)
    merged = {"prompt": "Transform the input"}
    merged.update(params)
    validated = AITransformParams.model_validate(merged)
    return await AITransformNode().run(
        _ctx(credentials if credentials is not None else {"llm": dict(FAKE_LLM)}),
        validated,
        items,
    )


async def _run_message(
    monkeypatch,
    responses: list[Any],
    items: list[dict[str, Any]] | None = None,
    *,
    credentials: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    **overrides: Any,
):
    _install_chat(monkeypatch, *responses)
    merged = dict(params or {})
    merged.update(overrides)
    validated = MessageAnAgentParams.model_validate(merged)
    return await MessageAnAgentNode().run(
        _ctx(credentials if credentials is not None else {"llm": dict(FAKE_LLM)}),
        validated,
        items or [],
    )


# ---------------------------------------------------------------------------
# Registration and parameter contracts
# ---------------------------------------------------------------------------


def test_parity_ai_nodes_register_idempotently():
    keys = {node.node_type for node in PARITY_AI_NODES}
    assert keys == {"ai_transform", "message_an_agent"}
    for node_class in PARITY_AI_NODES:
        assert NODE_REGISTRY.get(node_class.node_type) is node_class
        assert node_class.credential_types == ["llm"]
        assert node_class.idempotency == "non-idempotent"

    # The helper must be safe to call more than once.
    register_parity_ai_nodes()
    for node_class in PARITY_AI_NODES:
        assert NODE_REGISTRY.get(node_class.node_type) is node_class


def test_classify_requires_categories():
    with pytest.raises(ValidationError):
        AITransformParams(operation="classify", prompt="Pick one")


def test_extract_and_classify_force_json_output():
    assert (
        AITransformParams(operation="extract", prompt="x").output_format == "json"
    )
    assert (
        AITransformParams(
            operation="classify", prompt="x", categories=["a", "b"]
        ).output_format
        == "json"
    )


# ---------------------------------------------------------------------------
# ai_transform
# ---------------------------------------------------------------------------


async def test_ai_transform_requires_llm_credential():
    with pytest.raises(NodeExecutionError) as excinfo:
        await AITransformNode().run(
            _ctx(), AITransformParams(prompt="Do something"), [{"a": 1}]
        )
    assert excinfo.value.code == "CREDENTIALS_REQUIRED"
    assert excinfo.value.node_id == "ai_transform"
    assert CAPTURED == []


async def test_ai_transform_accepts_llm_credential_model(monkeypatch):
    credential = LLMCredential(
        provider="openai", api_key="sk-test", model="gpt-4o-mini"
    )
    result = await _run_transform(
        monkeypatch,
        [{"content": "done"}],
        [{"value": 1}],
        credentials={"llm": credential},
        input_field="value",
        output_field="result",
    )
    assert result.output_items == [{"value": 1, "result": "done"}]
    assert CAPTURED[0]["credential"]["provider"] == "openai"


async def test_ai_transform_prompt_credentials_and_output_shaping(monkeypatch):
    result = await _run_transform(
        monkeypatch,
        [{"content": "ALICE"}, {"content": "BOB"}],
        [{"profile": {"name": "alice"}}, {"profile": {"name": "bob"}}],
        input_field="profile.name",
        output_field="result.value",
        prompt="Uppercase every name.",
        provider="anthropic",
        model="claude-test",
        temperature=0.1,
        max_tokens=1234,
    )

    assert result.output_items == [
        {"profile": {"name": "alice"}, "result": {"value": "ALICE"}},
        {"profile": {"name": "bob"}, "result": {"value": "BOB"}},
    ]
    assert result.metadata["operation"] == "transform"
    assert result.metadata["model"] == "claude-test"
    assert result.metadata["input_count"] == 2

    first = CAPTURED[0]
    assert first["credential"]["provider"] == "anthropic"
    assert first["credential"]["model"] == "claude-test"
    assert first["kwargs"]["temperature"] == 0.1
    assert first["kwargs"]["max_tokens"] == 1234
    assert first["kwargs"]["response_json"] is False
    assert [m["role"] for m in first["messages"]] == ["system", "user"]
    assert "Uppercase every name." in first["messages"][1]["content"]
    assert "alice" in first["messages"][1]["content"]
    assert "Input item 1 of 2" in first["messages"][1]["content"]


async def test_ai_transform_multiple_input_fields(monkeypatch):
    result = await _run_transform(
        monkeypatch,
        [{"content": "Ada Lovelace"}],
        [{"first": "Ada", "last": "Lovelace", "ignored": True}],
        input_fields=["first", "last"],
        output_field="full_name",
    )
    assert result.output_items[0]["full_name"] == "Ada Lovelace"
    user_prompt = CAPTURED[0]["messages"][1]["content"]
    assert '"first": "Ada"' in user_prompt
    assert '"last": "Lovelace"' in user_prompt
    assert "ignored" not in user_prompt


async def test_ai_transform_missing_input_in_field_list_fails():
    with pytest.raises(NodeExecutionError) as excinfo:
        await AITransformNode().run(
            _ctx({"llm": dict(FAKE_LLM)}),
            AITransformParams(prompt="Do it", input_fields=["first", "last"]),
            [{"first": "Ada"}],
        )
    assert excinfo.value.code == "AI_TRANSFORM_INPUT_MISSING"
    assert "last" in excinfo.value.message
    assert CAPTURED == []


async def test_ai_transform_extract_uses_json_and_schema(monkeypatch):
    schema = {
        "type": "object",
        "properties": {"title": {"type": "string"}, "score": {"type": "integer"}},
        "required": ["title"],
    }
    result = await _run_transform(
        monkeypatch,
        [{"content": '```json\n{"title": "Report", "score": 3}\n```'}],
        [{"raw": "report body"}],
        operation="extract",
        prompt="Extract a title and score.",
        output_schema=schema,
        output_field="data",
    )

    assert result.output_items == [
        {"raw": "report body", "data": {"title": "Report", "score": 3}}
    ]
    call = CAPTURED[0]
    assert call["kwargs"]["response_json"] is True
    user_prompt = call["messages"][1]["content"]
    assert "Extract a title and score." in user_prompt
    assert '"required": ["title"]' in user_prompt
    assert "report body" in user_prompt


async def test_ai_transform_merge_result_merges_object(monkeypatch):
    result = await _run_transform(
        monkeypatch,
        [{"content": '{"summary": "short", "sentiment": "positive"}'}],
        [{"text": "long text"}],
        operation="extract",
        prompt="Extract fields",
        merge_result=True,
    )
    assert result.output_items == [
        {"text": "long text", "summary": "short", "sentiment": "positive"}
    ]


async def test_ai_transform_invalid_json_fails_typed(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_transform(
            monkeypatch,
            [{"content": "not json at all"}],
            [{"text": "x"}],
            operation="extract",
            prompt="Extract JSON",
        )
    assert excinfo.value.code == "AI_TRANSFORM_INVALID_OUTPUT"
    assert excinfo.value.node_id == "ai_transform"


async def test_ai_transform_missing_required_schema_field_fails(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_transform(
            monkeypatch,
            [{"content": '{"score": 2}'}],
            [{"text": "x"}],
            operation="extract",
            prompt="Extract JSON",
            output_schema={"type": "object", "required": ["title"]},
        )
    assert excinfo.value.code == "AI_TRANSFORM_INVALID_OUTPUT"
    assert "title" in excinfo.value.message


async def test_ai_transform_classify_returns_canonical_label(monkeypatch):
    result = await _run_transform(
        monkeypatch,
        [{"content": "POSITIVE"}, {"content": '{"label": "negative"}'}],
        [{"review": "great"}, {"review": "bad"}],
        operation="classify",
        prompt="Classify the review.",
        categories=["positive", "negative"],
        output_field="sentiment",
    )
    assert [item["sentiment"] for item in result.output_items] == [
        "positive",
        "negative",
    ]
    assert "Allowed labels: positive, negative" in CAPTURED[0]["messages"][1]["content"]


async def test_ai_transform_rejects_unknown_label(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_transform(
            monkeypatch,
            [{"content": "neutral"}],
            [{"review": "meh"}],
            operation="classify",
            prompt="Classify the review.",
            categories=["positive", "negative"],
        )
    assert excinfo.value.code == "AI_TRANSFORM_INVALID_OUTPUT"
    assert "neutral" in excinfo.value.message


async def test_ai_transform_missing_input_field_fails_without_llm_call():
    with pytest.raises(NodeExecutionError) as excinfo:
        await AITransformNode().run(
            _ctx({"llm": dict(FAKE_LLM)}),
            AITransformParams(prompt="Do it", input_field="missing"),
            [{"present": True}],
        )
    assert excinfo.value.code == "AI_TRANSFORM_INPUT_MISSING"
    assert CAPTURED == []


async def test_ai_transform_empty_response_fails_typed(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_transform(monkeypatch, [{"content": "   "}], [{"text": "x"}])
    assert excinfo.value.code == "AI_TRANSFORM_EMPTY_RESPONSE"


async def test_ai_transform_maps_llm_errors(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_transform(
            monkeypatch,
            [LLMError("provider exploded", code="LLM_HTTP_ERROR")],
            [{"text": "x"}],
        )
    assert excinfo.value.code == "LLM_HTTP_ERROR"
    assert excinfo.value.node_id == "ai_transform"


async def test_ai_transform_execute_alias(monkeypatch):
    result = await _run_transform(
        monkeypatch,
        [{"content": "ok"}],
        [{"text": "x"}],
        operation="execute",
    )
    assert result.output_items[0]["output"] == "ok"
    assert result.metadata["operation"] == "transform"


async def test_ai_transform_empty_input_returns_empty_without_llm():
    result = await AITransformNode().run(
        _ctx({"llm": dict(FAKE_LLM)}),
        AITransformParams(prompt="Do it"),
        [],
    )
    assert result.output_items == []
    assert result.metadata["input_count"] == 0
    assert CAPTURED == []


# ---------------------------------------------------------------------------
# message_an_agent
# ---------------------------------------------------------------------------


async def test_message_an_agent_requires_llm_credential():
    with pytest.raises(NodeExecutionError) as excinfo:
        await MessageAnAgentNode().run(
            _ctx(),
            MessageAnAgentParams(agent_id="agent-7", message="hello"),
            [],
        )
    assert excinfo.value.code == "CREDENTIALS_REQUIRED"
    assert excinfo.value.node_id == "message_an_agent"
    assert CAPTURED == []


async def test_message_an_agent_sends_message_and_shapes_output(monkeypatch):
    result = await _run_message(
        monkeypatch,
        [{"content": "Hello from the agent"}],
        params={
            "agent_id": "agent-7",
            "message": "Hello agent",
            "system_message": "Be terse.",
            "memory_type": "none",
            "provider": "deepseek",
            "model": "deepseek-test",
            "temperature": 0.3,
        },
    )

    item = result.output_items[0]
    assert item["response"] == "Hello from the agent"
    assert item["text"] == "Hello from the agent"
    assert item["agent_id"] == "agent-7"
    assert item["session_id"] == "agent-7"
    assert item["session_key"] == "wf_1_agent-7"
    assert item["memory_type"] == "none"
    assert item["history_messages"] == 0
    assert item["model"] == "deepseek-test"

    call = CAPTURED[0]
    assert call["credential"]["provider"] == "deepseek"
    assert call["credential"]["model"] == "deepseek-test"
    assert call["kwargs"]["temperature"] == 0.3
    assert call["kwargs"]["response_json"] is False
    assert call["messages"] == [
        {"role": "system", "content": "Be terse."},
        {"role": "user", "content": "Hello agent"},
    ]


async def test_message_an_agent_accepts_explicit_session_id(monkeypatch):
    result = await _run_message(
        monkeypatch,
        [{"content": "ok"}],
        params={
            "agent_id": "agent-alias",
            "session_id": "ai-agent-session-3",
            "message": "hi",
            "memory_type": "none",
        },
    )
    item = result.output_items[0]
    assert item["agent_id"] == "agent-alias"
    assert item["session_id"] == "ai-agent-session-3"
    assert item["session_key"] == "wf_1_ai-agent-session-3"


async def test_message_an_agent_reads_message_from_input_item(monkeypatch):
    result = await _run_message(
        monkeypatch,
        [{"content": "pong"}],
        [{"text": "ping"}],
        params={"agent_id": "agent-1", "message": "", "memory_type": "none"},
    )
    assert result.output_items[0]["response"] == "pong"
    assert CAPTURED[0]["messages"][-1] == {"role": "user", "content": "ping"}


async def test_message_an_agent_without_message_or_input_fails():
    with pytest.raises(NodeExecutionError) as excinfo:
        await MessageAnAgentNode().run(
            _ctx({"llm": dict(FAKE_LLM)}),
            MessageAnAgentParams(agent_id="agent-1", message=""),
            [],
        )
    assert excinfo.value.code == "INVALID_INPUT"
    assert CAPTURED == []


async def test_message_an_agent_reuses_session_history(
    monkeypatch, _memory_manager
):
    first = await _run_message(
        monkeypatch,
        [{"content": "First answer"}],
        params={
            "agent_id": "agent-history",
            "message": "First question",
            "memory_type": "window",
        },
    )
    assert first.output_items[0]["history_messages"] == 0

    second = await _run_message(
        monkeypatch,
        [{"content": "Second answer"}],
        params={
            "agent_id": "agent-history",
            "message": "Second question",
            "memory_type": "window",
        },
    )
    assert second.output_items[0]["history_messages"] == 2
    assert CAPTURED[1]["messages"] == [
        {"role": "user", "content": "First question"},
        {"role": "assistant", "content": "First answer"},
        {"role": "user", "content": "Second question"},
    ]

    stored = await _memory_manager.get_working_memory("wf_1_agent-history")
    contents = [message["content"] for message in stored.get_messages()]
    assert contents == [
        "First question",
        "First answer",
        "Second question",
        "Second answer",
    ]


async def test_message_an_agent_entity_and_scratchpad_memory(
    monkeypatch, _memory_manager
):
    entity_session = await _memory_manager.get_complete_memory("wf_1_agent-entity")
    entity_session.entities.set("user_name", "Ada")

    await _run_message(
        monkeypatch,
        [{"content": "Hello Ada"}],
        params={
            "agent_id": "agent-entity",
            "message": "What is my name?",
            "memory_type": "entity",
        },
    )
    entity_system = [
        m["content"] for m in CAPTURED[0]["messages"] if m["role"] == "system"
    ]
    assert any("user_name: Ada" in content for content in entity_system)

    scratch_session = await _memory_manager.get_complete_memory(
        "wf_1_agent-scratch"
    )
    scratch_session.scratchpad.set("plan", "ship the release")

    await _run_message(
        monkeypatch,
        [{"content": "Noted"}],
        params={
            "agent_id": "agent-scratch",
            "message": "What is the plan?",
            "memory_type": "scratchpad",
        },
    )
    scratch_system = [
        m["content"] for m in CAPTURED[1]["messages"] if m["role"] == "system"
    ]
    assert any("plan: ship the release" in content for content in scratch_system)
    notes = scratch_session.scratchpad.list_notes()
    assert any(
        "What is the plan?" in note["content"] and "Noted" in note["content"]
        for note in notes
    )


async def test_message_an_agent_reset_session_clears_history(
    monkeypatch, _memory_manager
):
    await _run_message(
        monkeypatch,
        [{"content": "Old answer"}],
        params={
            "agent_id": "agent-reset",
            "message": "Old question",
            "memory_type": "window",
        },
    )
    result = await _run_message(
        monkeypatch,
        [{"content": "Fresh answer"}],
        params={
            "agent_id": "agent-reset",
            "message": "Fresh question",
            "memory_type": "window",
            "reset_session": True,
        },
    )
    assert result.output_items[0]["history_messages"] == 0
    assert CAPTURED[1]["messages"] == [
        {"role": "user", "content": "Fresh question"}
    ]


async def test_message_an_agent_max_history_trims_old_turns(monkeypatch):
    await _run_message(
        monkeypatch,
        [{"content": "A1"}],
        params={"agent_id": "agent-trim", "message": "Q1", "memory_type": "window"},
    )
    result = await _run_message(
        monkeypatch,
        [{"content": "A2"}],
        params={
            "agent_id": "agent-trim",
            "message": "Q2",
            "memory_type": "window",
            "max_history": 1,
        },
    )
    assert result.output_items[0]["history_messages"] == 1
    assert CAPTURED[1]["messages"] == [
        {"role": "assistant", "content": "A1"},
        {"role": "user", "content": "Q2"},
    ]


async def test_message_an_agent_json_response_and_fallback(monkeypatch):
    result = await _run_message(
        monkeypatch,
        [{"content": '{"answer": "yes"}'}],
        params={
            "agent_id": "agent-json",
            "message": "Reply as JSON",
            "memory_type": "none",
            "response_format": "json",
        },
    )
    item = result.output_items[0]
    assert item["response"] == {"answer": "yes"}
    assert item["json"] == {"answer": "yes"}
    assert CAPTURED[0]["kwargs"]["response_json"] is True

    fallback = await _run_message(
        monkeypatch,
        [{"content": "plain text"}],
        params={
            "agent_id": "agent-json",
            "message": "Reply as JSON",
            "memory_type": "none",
            "response_format": "json",
        },
    )
    fallback_item = fallback.output_items[0]
    assert fallback_item["response"] == "plain text"
    assert fallback_item["json_parse_error"] is True
    assert "json" not in fallback_item


async def test_message_an_agent_maps_llm_errors(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_message(
            monkeypatch,
            [LLMError("agent backend down", code="LLM_HTTP_ERROR")],
            params={"agent_id": "agent-1", "message": "hi", "memory_type": "none"},
        )
    assert excinfo.value.code == "LLM_HTTP_ERROR"
    assert excinfo.value.node_id == "message_an_agent"


async def test_message_an_agent_empty_response_fails_typed(monkeypatch):
    with pytest.raises(NodeExecutionError) as excinfo:
        await _run_message(
            monkeypatch,
            [{"content": "   "}],
            params={"agent_id": "agent-1", "message": "hi", "memory_type": "none"},
        )
    assert excinfo.value.code == "AI_AGENT_EMPTY_RESPONSE"


async def test_message_an_agent_execute_alias(monkeypatch):
    result = await _run_message(
        monkeypatch,
        [{"content": "ok"}],
        params={
            "operation": "execute",
            "agent_id": "agent-1",
            "message": "hi",
            "memory_type": "none",
        },
    )
    assert result.output_items[0]["response"] == "ok"


async def test_message_an_agent_none_does_not_store_session(
    monkeypatch, _memory_manager
):
    await _run_message(
        monkeypatch,
        [{"content": "one-off"}],
        params={"agent_id": "agent-none", "message": "hi", "memory_type": "none"},
    )
    info = await _memory_manager.get_session_info("wf_1_agent-none")
    assert info["exists"] is False
