"""Activation readiness and trigger recommendations.

A workflow may be saved and run manually without a trigger, but it must not
be *active* (armed for automatic runs) unless it contains at least one
event-driven trigger.  Manual Trigger is deliberately excluded: pressing Run
is always available and is not an activation source.

The recommendation rules are deterministic and local.  They inspect the
workflow name, description, and node types so the editor can propose the
most sensible trigger immediately, without an external model call.
"""

from __future__ import annotations

import re
from typing import Any

from app.nodes.registry import NODE_REGISTRY
from app.schemas.workflow import Connection, NodePosition, Workflow, WorkflowNode
from app.triggers.paths import regenerate_trigger_path
from app.triggers.registry import TRIGGER_NODE_TYPES

# Manual runs stay available for every workflow.  Error and sub-workflow
# triggers are real event sources (they are invoked by the runtime), so a
# handler/sub-workflow may be armed without adding a second trigger.
_NON_ACTIVATING_TYPES = frozenset({"manual_trigger"})
_EXTRA_ACTIVATION_TYPES = frozenset({
    "error_trigger",
    "execute_workflow_trigger",
    "sub_workflow_trigger",
    "when_executed_by_another_workflow",
})

def activation_trigger_types() -> frozenset[str]:
    """Current activation types.

    ``TRIGGER_NODE_TYPES`` is mutable: optional native pollers register their
    node types at runtime.  Recompute instead of freezing an import-time copy.
    """
    return frozenset(
        (TRIGGER_NODE_TYPES | _EXTRA_ACTIVATION_TYPES) - _NON_ACTIVATING_TYPES
    )

# Entry nodes that are not activation sources but must not be treated as
# regular downstream tasks when rewiring a recommendation.
_SPECIAL_ENTRY_TYPES = frozenset({
    "manual_trigger",
    "error_trigger",
    "execute_workflow_trigger",
    "sub_workflow_trigger",
    "when_executed_by_another_workflow",
})

_RECOMMENDATION_META: dict[str, dict[str, str]] = {
    "schedule": {
        "label": "Schedule Trigger",
        "category": "Time",
        "description": "Run automatically at a set time or interval.",
        "reason": (
            "This workflow looks like recurring data work. A schedule lets it "
            "run unattended on a predictable cadence."
        ),
    },
    "webhook": {
        "label": "Webhook Trigger",
        "category": "Event",
        "description": "Start the moment another system sends an event.",
        "reason": (
            "This workflow reacts to inbound data. A webhook starts it immediately "
            "whenever the source system calls your URL."
        ),
    },
    "form_trigger": {
        "label": "Form Trigger",
        "category": "People",
        "description": "Start when someone submits a public form.",
        "reason": (
            "This workflow looks like an intake process. A form gives people a "
            "simple, validated way to start it."
        ),
    },
    "chat_trigger": {
        "label": "Chat Trigger",
        "category": "Conversation",
        "description": "Start for every message sent to a public chat.",
        "reason": (
            "This workflow is conversational. A chat trigger starts it for every "
            "incoming message and can return a reply."
        ),
    },
    "error_trigger": {
        "label": "Error Trigger",
        "category": "Event",
        "description": "Start when another workflow fails.",
        "reason": "This workflow is an error handler. It arms when linked executions fail.",
    },
}

_DATA_NODE_TYPES = frozenset({
    "flowsmith.data_load", "csv_parser", "dataload", "csv_json_transform",
    "loop", "loop_over_items", "if_condition", "switch", "code", "http_request",
    "database_query", "aggregate", "compare_datasets", "split", "merge",
    "send_email", "slack", "salesforce", "hubspot", "google_sheets_trigger",
    "microsoft_excel", "airtable", "notion",
})

_SCHEDULE_WORDS = (
    "schedule", "cron", "daily", "hourly", "weekly", "monthly", "nightly",
    "every", "sync", "import", "export", "report", "batch", "etl", "refresh",
    "backup", "digest",
)
_WEBHOOK_WORDS = (
    "webhook", "inbound", "callback", "event", "realtime", "real-time",
    "order", "shipment", "notification", "api trigger",
)
_FORM_WORDS = (
    "form", "survey", "intake", "submission", "contact us", "lead capture",
    "questionnaire", "application",
)
_CHAT_WORDS = (
    "chat", "assistant", "conversation", "support bot", "chatbot", "bot ",
    "message reply", "customer support",
)
_ERROR_WORDS = (
    "error", "failure", "failed", "handler", "exception",
)
_CHAT_NODE_TYPES = frozenset({
    "chat_trigger", "ai", "ai_agent", "ai_agent_node", "llm", "openai",
    "anthropic", "memory", "rag_pipeline", "embeddings",
})


def canonical_trigger_type(node_type: str) -> str:
    """Fold legacy aliases onto the canonical trigger type."""
    if node_type in ("sub_workflow_trigger", "when_executed_by_another_workflow"):
        return "execute_workflow_trigger"
    return node_type


def _node_label(node_type: str) -> str:
    meta = _RECOMMENDATION_META.get(node_type)
    if meta:
        return meta["label"]
    cls = NODE_REGISTRY.get(node_type)
    if cls is not None:
        return cls.display_name
    return node_type.replace("_", " ").title()


def activation_triggers(workflow: Workflow) -> list[dict[str, Any]]:
    """Every node in the workflow that can arm automatic runs."""
    result: list[dict[str, Any]] = []
    activation_types = activation_trigger_types()
    for node in workflow.nodes:
        canonical = canonical_trigger_type(node.type)
        if canonical not in activation_types:
            continue
        result.append({
            "node_id": node.id,
            "type": canonical,
            "display_name": _node_label(canonical),
        })
    return result


def has_activation_trigger(workflow: Workflow) -> bool:
    return bool(activation_triggers(workflow))


def _workflow_text(workflow: Workflow) -> str:
    parts = [workflow.name or ""]
    description = (workflow.settings or {}).get("description")
    if isinstance(description, str):
        parts.append(description)
    for node in workflow.nodes:
        parts.extend((node.id, node.type, node.name or ""))
    return " ".join(parts).lower()


def _matches_any(text: str, words: tuple[str, ...]) -> bool:
    """Whole-word/phrase match so 'transform' never looks like 'form'."""
    for word in words:
        cleaned = word.strip()
        if not cleaned:
            continue
        pattern = rf"(?<![a-z0-9]){re.escape(cleaned)}(?![a-z0-9])"
        if re.search(pattern, text):
            return True
    return False


def _params_for(trigger_type: str, workflow: Workflow) -> dict[str, Any]:
    if trigger_type == "schedule":
        return {
            "rules": [
                {"id": "rule0", "interval": "days", "value": 1, "timezone": "UTC"},
            ],
        }
    if trigger_type == "webhook":
        return {
            "path": regenerate_trigger_path("webhook", ""),
            "method": "POST",
            "overlap_policy": "skip",
        }
    if trigger_type == "form_trigger":
        return {
            "path": regenerate_trigger_path("form_trigger", ""),
            "title": (workflow.name or "Form")[:120],
            "fields": [],
            "public_enabled": True,
        }
    if trigger_type == "chat_trigger":
        return {
            "path": regenerate_trigger_path("chat_trigger", ""),
            "title": (workflow.name or "Chat")[:120],
            "greeting": "How can I help?",
            "public_enabled": True,
        }
    return {}


def recommend_triggers(workflow: Workflow) -> list[dict[str, Any]]:
    """Three ranked trigger options, best first, ready to add in one click."""
    text = _workflow_text(workflow)
    node_types = {node.type for node in workflow.nodes}
    data_workflow = bool(node_types & _DATA_NODE_TYPES)
    webhook_shape = "respond_to_webhook" in node_types or "http_request" in node_types
    chat_shape = bool(node_types & _CHAT_NODE_TYPES)

    scores: dict[str, int] = {
        "schedule": 58,
        "webhook": 36,
        "form_trigger": 28,
        "chat_trigger": 20,
        "error_trigger": 12,
    }
    if data_workflow:
        scores["schedule"] += 18
    if _matches_any(text, _SCHEDULE_WORDS):
        scores["schedule"] += 14
    if webhook_shape:
        scores["webhook"] += 16
    if _matches_any(text, _WEBHOOK_WORDS):
        scores["webhook"] += 24
    if _matches_any(text, _FORM_WORDS):
        scores["form_trigger"] += 48
    if _matches_any(text, _CHAT_WORDS) or chat_shape:
        scores["chat_trigger"] += 52
    if _matches_any(text, _ERROR_WORDS):
        scores["error_trigger"] += 70

    ranked = sorted(scores, key=lambda key: (-scores[key], key))
    top = ranked[:3]
    recommendations: list[dict[str, Any]] = []
    for index, trigger_type in enumerate(top):
        meta = _RECOMMENDATION_META[trigger_type]
        recommendations.append({
            "type": trigger_type,
            "label": meta["label"],
            "category": meta["category"],
            "description": meta["description"],
            "reason": meta["reason"],
            "recommended": index == 0,
            "confidence": max(0.5, min(0.98, round(scores[trigger_type] / 100, 2))),
            "parameters": _params_for(trigger_type, workflow),
        })
    return recommendations


def build_activation_readiness(workflow: Workflow) -> dict[str, Any]:
    """The activation contract shared by the API and the editor modal."""
    triggers = activation_triggers(workflow)
    can_activate = bool(triggers)
    return {
        "can_activate": can_activate,
        "manual_run_available": True,
        "activation_triggers": triggers,
        "recommended_triggers": [] if can_activate else recommend_triggers(workflow),
    }


def _unique_node_id(workflow: Workflow, base: str) -> str:
    existing = {node.id for node in workflow.nodes}
    index = 1
    while f"{base}_{index}" in existing:
        index += 1
    return f"{base}_{index}"


def _position_for(workflow: Workflow, targets: list[tuple[str, str]]) -> NodePosition:
    target_ids = {target for target, _ in targets}
    nodes = list(workflow.nodes)
    if not nodes:
        return NodePosition(x=0, y=0)
    relevant = [node for node in nodes if node.id in target_ids] or nodes
    min_x = min(node.position.x for node in nodes)
    y_values = sorted(node.position.y for node in relevant)
    y = y_values[len(y_values) // 2]
    return NodePosition(x=round(min_x - 320), y=round(y))


def _entry_targets(
    workflow: Workflow,
    manual_ids: set[str],
) -> list[tuple[str, str]]:
    manual_edges = [
        conn for conn in workflow.connections
        if conn.source in manual_ids and conn.target not in manual_ids
    ]
    if manual_edges:
        return [(conn.target, conn.targetHandle or "main") for conn in manual_edges]

    incoming = {conn.target for conn in workflow.connections}
    activation_types = activation_trigger_types()
    candidates = [
        node for node in workflow.nodes
        if node.id not in incoming
        and node.id not in manual_ids
        and node.type not in activation_types
        and node.type not in _SPECIAL_ENTRY_TYPES
    ]
    if not candidates:
        candidates = [
            node for node in workflow.nodes
            if node.id not in manual_ids
            and node.type not in activation_types
            and node.type not in _SPECIAL_ENTRY_TYPES
        ]
    if not candidates:
        return []
    if len(candidates) > 1:
        candidates = sorted(candidates, key=lambda node: (node.position.x, node.position.y))
    return [(node.id, "main") for node in candidates]


def _validated_schedule_parameters(parameters: dict[str, Any]) -> dict[str, Any]:
    """Validate schedule rules supplied at activation time."""
    from pydantic import ValidationError
    from app.nodes.schedule import ScheduleTriggerParams

    if not isinstance(parameters, dict):
        raise ValueError("Schedule parameters must be an object.")
    try:
        parsed = ScheduleTriggerParams.model_validate(parameters)
    except (ValidationError, ValueError) as exc:
        raise ValueError(f"Invalid schedule trigger configuration: {exc}") from exc
    return parsed.model_dump(mode="json", exclude_none=True)


def add_activation_trigger(
    workflow: Workflow,
    trigger_type: str,
    parameters: dict[str, Any] | None = None,
) -> tuple[Workflow, dict[str, Any]]:
    """Insert an event trigger and wire it to the workflow's entry step.

    Manual Trigger nodes are replaced by the new event trigger so the graph
    does not gain a second parent for the first task (which would change the
    merge behavior of manual runs).  Manual execution via the Run button is
    unaffected.  Schedule triggers accept caller-supplied rules so the
    activation dialog can configure the schedule before activating.
    """
    canonical = canonical_trigger_type(trigger_type)
    available = {item["type"] for item in recommend_triggers(workflow)}
    available.update({"schedule", "webhook", "form_trigger", "chat_trigger", "error_trigger"})
    if canonical not in available:
        raise ValueError(f"Unsupported activation trigger '{trigger_type}'.")

    node_parameters = _params_for(canonical, workflow)
    if canonical == "schedule" and parameters is not None:
        node_parameters = _validated_schedule_parameters(parameters)

    manual_ids = {node.id for node in workflow.nodes if node.type == "manual_trigger"}
    targets = _entry_targets(workflow, manual_ids)
    node_id = _unique_node_id(workflow, canonical)
    meta = _RECOMMENDATION_META.get(canonical, {})
    node = WorkflowNode(
        id=node_id,
        type=canonical,
        version=1,
        position=_position_for(workflow, targets),
        parameters=node_parameters,
        settings={},
        name=meta.get("label") or _node_label(canonical),
    )

    connections = [
        conn for conn in workflow.connections
        if conn.source not in manual_ids and conn.target not in manual_ids
    ]
    seen = {(conn.source, conn.sourceHandle, conn.target, conn.targetHandle) for conn in connections}
    for target, target_handle in targets:
        key = (node.id, "main", target, target_handle or "main")
        if key in seen:
            continue
        seen.add(key)
        connections.append(Connection(
            source=node.id,
            sourceHandle="main",
            target=target,
            targetHandle=target_handle or "main",
        ))

    workflow.nodes = [n for n in workflow.nodes if n.id not in manual_ids] + [node]
    workflow.connections = connections
    return workflow, {
        "node_id": node.id,
        "type": canonical,
        "label": node.name,
        "parameters": node.parameters,
        "replaced_manual_trigger": bool(manual_ids),
    }
