"""Native lifecycle/test trigger classification (Phase 47, W28).

The reference inventory contains core-node trigger aliases that are not
vendor webhooks:

* ``workflow_trigger`` -- fires when the workflow itself is updated or activated.
* ``simulate_trigger`` -- test-only trigger that feeds mock data through a
  workflow.

Flowsmith does not dispatch executions for its own workflow-save/activate
lifecycle events, so ``workflow_trigger`` stays an explicit unsupported key
with a concrete reason. ``simulate_trigger`` is different: the saved
WorkflowTest runtime and the manual Run API already provide real, test-only
trigger execution, so it is bound to those runtimes instead of inventing a new
scheduler or webhook.

``flow_trigger`` is handled separately as a retired upstream integration.  It
gets deprecation metadata only: no verifier, no node class, no webhook path and
no external endpoint configuration.

This module is pure metadata plus runtime bindings.  It contains no FastAPI
imports and registers nothing by itself; the node registry can materialise
:class:`~app.triggers.native_handshake_triggers.TriggerNodeClassMetadata` for
the supported alias when the integration layer is ready.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.triggers.native_handshake_triggers import TriggerNodeClassMetadata

__all__ = [
    "DEPRECATED_LIFECYCLE_TRIGGERS",
    "IMPLEMENTED_LIFECYCLE_TRIGGERS",
    "LIFECYCLE_TRIGGER_KEYS",
    "LifecycleRuntimeBinding",
    "LifecycleTriggerResolution",
    "NativeLifecycleTriggerSpec",
    "RetiredTrigger",
    "UNSUPPORTED_LIFECYCLE_TRIGGERS",
    "get_lifecycle_trigger",
    "resolve_lifecycle_trigger",
]


@dataclass(frozen=True)
class LifecycleRuntimeBinding:
    """A real existing runtime entry point backing a lifecycle trigger."""

    runtime_key: str
    runtime_node_type: str
    execution_trigger: str
    api_path: str
    description: str
    test_only: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "runtime_key": self.runtime_key,
            "runtime_node_type": self.runtime_node_type,
            "execution_trigger": self.execution_trigger,
            "api_path": self.api_path,
            "description": self.description,
            "test_only": self.test_only,
        }


@dataclass(frozen=True)
class NativeLifecycleTriggerSpec:
    """A supported core trigger with one or more real runtime bindings."""

    node_type: str
    display_name: str
    description: str
    class_name: str
    base_class: str
    parameters_schema: str
    runtimes: tuple[LifecycleRuntimeBinding, ...]
    lifecycle_events: tuple[str, ...]
    category: str = "Triggers"
    icon: str = "manual_trigger"
    notes: str = ""

    @property
    def node_class_metadata(self) -> TriggerNodeClassMetadata:
        return TriggerNodeClassMetadata(
            node_type=self.node_type,
            class_name=self.class_name,
            display_name=self.display_name,
            description=self.description,
            category=self.category,
            icon=self.icon,
            base_class=self.base_class,
            parameters_schema=self.parameters_schema,
            registration_module="app.nodes.registry",
            delivery_authentication="not_applicable",
            signature_verified=False,
            handshake="none",
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_type": self.node_type,
            "display_name": self.display_name,
            "description": self.description,
            "class_name": self.class_name,
            "base_class": self.base_class,
            "parameters_schema": self.parameters_schema,
            "category": self.category,
            "icon": self.icon,
            "runtimes": [binding.as_dict() for binding in self.runtimes],
            "lifecycle_events": list(self.lifecycle_events),
            "notes": self.notes,
        }


@dataclass(frozen=True)
class RetiredTrigger:
    """Explicit deprecation metadata for a retired upstream integration."""

    node_type: str
    display_name: str
    reason: str
    upstream_status: str
    replacement_node_types: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_type": self.node_type,
            "display_name": self.display_name,
            "reason": self.reason,
            "upstream_status": self.upstream_status,
            "replacement_node_types": list(self.replacement_node_types),
            "node_class": None,
            "runtime": None,
        }


@dataclass(frozen=True)
class LifecycleTriggerResolution:
    """The audited status of one lifecycle/test trigger key."""

    node_type: str
    status: str
    reason: str
    spec: NativeLifecycleTriggerSpec | None = None
    retired: RetiredTrigger | None = None

    @property
    def supported(self) -> bool:
        return self.status == "native"

    @property
    def node_class_metadata(self) -> TriggerNodeClassMetadata | None:
        return self.spec.node_class_metadata if self.spec is not None else None


_SIMULATE_TRIGGER = NativeLifecycleTriggerSpec(
    node_type="simulate_trigger",
    display_name="Simulate Trigger",
    description=(
        "Test-only trigger backed by the saved WorkflowTest runtime: injects "
        "saved test data and blocks unmatched outbound calls."
    ),
    class_name="SimulateTriggerNode",
    base_class="ManualTriggerNode",
    parameters_schema="ManualTriggerParams",
    icon="manual_trigger",
    runtimes=(
        LifecycleRuntimeBinding(
            runtime_key="workflow_test",
            runtime_node_type="manual_trigger",
            execution_trigger="test",
            api_path="/api/workflows/{workflow_id}/tests/{test_id}/run",
            description=(
                "Runs a saved WorkflowTest with trigger='test' and _test_run "
                "metadata; mock rules answer matched calls and unmatched "
                "outbound calls are blocked."
            ),
            test_only=True,
        ),
        LifecycleRuntimeBinding(
            runtime_key="manual_run",
            runtime_node_type="manual_trigger",
            execution_trigger="manual",
            api_path="/api/workflows/{workflow_id}/run",
            description=(
                "Runs the workflow from the editor Run action with "
                "trigger='manual'; the manual trigger node passes supplied "
                "items or a single success item."
            ),
        ),
    ),
    lifecycle_events=("test.run", "manual.run"),
    notes=(
        "This is the native analogue of the reference test trigger: it never "
        "opens an inbound HTTP endpoint and never mutates production systems "
        "during a saved test run."
    ),
)


#: Keys supported by a real existing runtime in this codebase.
IMPLEMENTED_LIFECYCLE_TRIGGERS: dict[str, NativeLifecycleTriggerSpec] = {
    _SIMULATE_TRIGGER.node_type: _SIMULATE_TRIGGER,
}

#: Keys with no real lifecycle emitter in this codebase.
UNSUPPORTED_LIFECYCLE_TRIGGERS: dict[str, str] = {
    "workflow_trigger": (
        "workflow_trigger is unsupported: the reference node fires on workflow "
        "update/activate lifecycle events. Flowsmith applies activation and saves "
        "in the API/trigger-sync path without dispatching executions for those "
        "events, and execute_workflow_trigger only covers 'executed by another "
        "workflow'. No lifecycle event emitter exists, so a native node would be "
        "a fake trigger."
    ),
}

#: Keys whose upstream integration is retired; metadata is kept, runtime is not.
DEPRECATED_LIFECYCLE_TRIGGERS: dict[str, RetiredTrigger] = {
    "flow_trigger": RetiredTrigger(
        node_type="flow_trigger",
        display_name="Flow Trigger",
        reason=(
            "flow_trigger is retired: the upstream Flow integration and its "
            "task/list subscription contract are no longer available, so there "
            "is no reachable provider API or delivery contract to verify. The "
            "catalog entry is deprecation metadata only; no node class, webhook "
            "path or external endpoint is exposed."
        ),
        upstream_status="retired",
        replacement_node_types=("webhook", "schedule"),
    ),
}

LIFECYCLE_TRIGGER_KEYS: tuple[str, ...] = (
    "flow_trigger",
    "simulate_trigger",
    "workflow_trigger",
)


def get_lifecycle_trigger(node_type: str) -> NativeLifecycleTriggerSpec | None:
    """Return the supported spec for ``node_type``, or ``None``."""
    return IMPLEMENTED_LIFECYCLE_TRIGGERS.get(str(node_type or ""))


def resolve_lifecycle_trigger(node_type: str) -> LifecycleTriggerResolution:
    """Resolve a lifecycle/test key to native, unsupported or deprecated status."""
    key = str(node_type or "")
    spec = IMPLEMENTED_LIFECYCLE_TRIGGERS.get(key)
    if spec is not None:
        return LifecycleTriggerResolution(
            node_type=key,
            status="native",
            reason=spec.notes,
            spec=spec,
        )
    retired = DEPRECATED_LIFECYCLE_TRIGGERS.get(key)
    if retired is not None:
        return LifecycleTriggerResolution(
            node_type=key,
            status="deprecated",
            reason=retired.reason,
            retired=retired,
        )
    reason = UNSUPPORTED_LIFECYCLE_TRIGGERS.get(key)
    if reason is not None:
        return LifecycleTriggerResolution(
            node_type=key,
            status="unsupported",
            reason=reason,
        )
    return LifecycleTriggerResolution(
        node_type=key,
        status="unknown",
        reason=f"No lifecycle/test trigger metadata is defined for {key!r}.",
    )
