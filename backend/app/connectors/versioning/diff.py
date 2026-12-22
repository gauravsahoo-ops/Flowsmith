"""Structural compatibility analysis between connector definitions."""

from __future__ import annotations

from typing import Any

from app.connectors import ConnectorDefinitionV1


def as_definition_dict(definition: Any) -> dict[str, Any]:
    if isinstance(definition, dict):
        return definition
    if hasattr(definition, "model_dump"):
        return definition.model_dump(mode="json")
    raise TypeError("Unsupported connector definition type.")


def parse_definition(definition: dict[str, Any] | Any) -> ConnectorDefinitionV1:
    if isinstance(definition, ConnectorDefinitionV1):
        return definition
    return ConnectorDefinitionV1.model_validate(definition)


def _schemas_equal(left: Any, right: Any) -> bool:
    return left == right


def _schema_issues(old_schema: dict[str, Any] | None, new_schema: dict[str, Any] | None) -> tuple[list[str], list[str]]:
    """Return (breaking, compatible) notes for one JSON schema."""
    old_obj: dict[str, Any] = old_schema if isinstance(old_schema, dict) else {}
    new_obj: dict[str, Any] = new_schema if isinstance(new_schema, dict) else {}
    breaking: list[str] = []
    compatible: list[str] = []
    old_props_raw = old_obj.get("properties")
    new_props_raw = new_obj.get("properties")
    old_props: dict[str, Any] = old_props_raw if isinstance(old_props_raw, dict) else {}
    new_props: dict[str, Any] = new_props_raw if isinstance(new_props_raw, dict) else {}
    old_required = set(old_obj.get("required") or [])
    new_required = set(new_obj.get("required") or [])

    for name in sorted(new_required - old_required):
        breaking.append(f"required parameter '{name}' added")
    for name in sorted(old_required - new_required):
        compatible.append(f"required parameter '{name}' relaxed")

    for name in sorted(set(old_props) - set(new_props)):
        breaking.append(f"parameter '{name}' removed")
    for name in sorted(set(new_props) - set(old_props)):
        compatible.append(f"parameter '{name}' added")

    for name in sorted(set(old_props) & set(new_props)):
        old_prop = old_props[name] if isinstance(old_props[name], dict) else {}
        new_prop = new_props[name] if isinstance(new_props[name], dict) else {}
        old_type = old_prop.get("type")
        new_type = new_prop.get("type")
        if old_type and new_type and old_type != new_type:
            breaking.append(f"parameter '{name}' type changed from {old_type!r} to {new_type!r}")
        old_enum = old_prop.get("enum")
        new_enum = new_prop.get("enum")
        if isinstance(old_enum, list) and isinstance(new_enum, list):
            removed = [v for v in old_enum if v not in new_enum]
            if removed:
                breaking.append(f"parameter '{name}' enum values removed: {removed}")
        if old_prop.get("default") != new_prop.get("default"):
            compatible.append(f"parameter '{name}' default changed")
    if not breaking and not compatible and not _schemas_equal(old_schema, new_schema):
        compatible.append("schema metadata changed")
    return breaking, compatible


def diff_connector_definitions(
    old_definition: dict[str, Any] | ConnectorDefinitionV1,
    new_definition: dict[str, Any] | ConnectorDefinitionV1,
) -> dict[str, Any]:
    """Compare two definitions and classify changes as breaking or compatible."""
    old = parse_definition(old_definition)
    new = parse_definition(new_definition)

    operations_added: list[str] = []
    operations_removed: list[str] = []
    operations_changed: list[dict[str, Any]] = []
    triggers_added: list[str] = []
    triggers_removed: list[str] = []
    triggers_changed: list[dict[str, Any]] = []
    credential_breaking: list[str] = []
    credential_compatible: list[str] = []
    reasons: list[str] = []
    compatible_notes: list[str] = []

    old_ops = old.operations or {}
    new_ops = new.operations or {}
    for key in sorted(set(new_ops) - set(old_ops)):
        operations_added.append(key)
        compatible_notes.append(f"operation '{key}' added")
    for key in sorted(set(old_ops) - set(new_ops)):
        operations_removed.append(key)
        reasons.append(f"operation '{key}' removed")
    for key in sorted(set(old_ops) & set(new_ops)):
        old_op = old_ops[key]
        new_op = new_ops[key]
        item_breaking: list[str] = []
        item_compatible: list[str] = []
        for label, old_schema, new_schema in (
            ("input", getattr(old_op, "input_schema", None), getattr(new_op, "input_schema", None)),
            ("output", getattr(old_op, "output_schema", None), getattr(new_op, "output_schema", None)),
        ):
            b, c = _schema_issues(old_schema, new_schema)
            item_breaking.extend(f"{label}: {note}" for note in b)
            item_compatible.extend(f"{label}: {note}" for note in c)
        old_cred = getattr(old_op, "credential_require", None)
        new_cred = getattr(new_op, "credential_require", None)
        if old_cred != new_cred:
            item_breaking.append(
                f"credential requirement changed from '{old_cred}' to '{new_cred}'"
            )
        if item_breaking or item_compatible:
            operations_changed.append(
                {
                    "operation": key,
                    "breaking": item_breaking,
                    "compatible": item_compatible,
                }
            )
            reasons.extend(f"operation '{key}': {note}" for note in item_breaking)
            compatible_notes.extend(f"operation '{key}': {note}" for note in item_compatible)

    old_triggers = old.triggers or {}
    new_triggers = new.triggers or {}
    for key in sorted(set(new_triggers) - set(old_triggers)):
        triggers_added.append(key)
        compatible_notes.append(f"trigger '{key}' added")
    for key in sorted(set(old_triggers) - set(new_triggers)):
        triggers_removed.append(key)
        reasons.append(f"trigger '{key}' removed")
    for key in sorted(set(old_triggers) & set(new_triggers)):
        old_trigger = old_triggers[key]
        new_trigger = new_triggers[key]
        item_breaking = []
        item_compatible = []
        b, c = _schema_issues(
            getattr(old_trigger, "configuration_schema", None),
            getattr(new_trigger, "configuration_schema", None),
        )
        item_breaking.extend(f"configuration: {note}" for note in b)
        item_compatible.extend(f"configuration: {note}" for note in c)
        if getattr(old_trigger, "trigger_type", None) != getattr(new_trigger, "trigger_type", None):
            item_breaking.append("trigger type changed")
        if getattr(old_trigger, "credential_require", None) != getattr(new_trigger, "credential_require", None):
            item_breaking.append("credential requirement changed")
        if item_breaking or item_compatible:
            triggers_changed.append(
                {"trigger": key, "breaking": item_breaking, "compatible": item_compatible}
            )
            reasons.extend(f"trigger '{key}': {note}" for note in item_breaking)
            compatible_notes.extend(f"trigger '{key}': {note}" for note in item_compatible)

    old_creds = old.credential_types or {}
    new_creds = new.credential_types or {}
    for key in sorted(set(old_creds) - set(new_creds)):
        credential_breaking.append(f"credential type '{key}' removed")
    for key in sorted(set(new_creds) - set(old_creds)):
        credential_compatible.append(f"credential type '{key}' added")
    for key in sorted(set(old_creds) & set(new_creds)):
        old_ct = old_creds[key]
        new_ct = new_creds[key]
        old_secret = set(getattr(old_ct, "secret_fields", []) or [])
        new_secret = set(getattr(new_ct, "secret_fields", []) or [])
        if old_secret - new_secret:
            credential_breaking.append(
                f"credential type '{key}' secret fields changed: {sorted(old_secret - new_secret)}"
            )
        old_schema = getattr(old_ct, "validation_schema", None) or {}
        new_schema = getattr(new_ct, "validation_schema", None) or {}
        b, c = _schema_issues(old_schema, new_schema)
        credential_breaking.extend(f"credential type '{key}': {note}" for note in b)
        credential_compatible.extend(f"credential type '{key}': {note}" for note in c)
        if getattr(old_ct, "encryption_required", None) != getattr(new_ct, "encryption_required", None):
            credential_breaking.append(f"credential type '{key}' encryption requirement changed")
    reasons.extend(credential_breaking)
    compatible_notes.extend(credential_compatible)

    return {
        "breaking": bool(reasons),
        "reasons": reasons,
        "compatible_notes": compatible_notes,
        "operations_added": operations_added,
        "operations_removed": operations_removed,
        "operations_changed": operations_changed,
        "triggers_added": triggers_added,
        "triggers_removed": triggers_removed,
        "triggers_changed": triggers_changed,
        "credential_breaking": credential_breaking,
        "credential_compatible": credential_compatible,
        "old_version": old.connector_version,
        "new_version": new.connector_version,
    }
