"""Declarative and pluggable version-specific configuration migrations.

Release metadata may declare a list of migration descriptors. Each descriptor
has a stable ``id``, optional ``reversible`` / ``external_side_effects`` flags
and a list of generic rules that transform workflow node configuration:

* ``rename_operation``     — map an operation key.
* ``rename_parameter``     — move one parameter value to a new key.
* ``set_parameter_default`` — supply a newly introduced parameter default.
* ``remove_parameter``     — drop an obsolete parameter.
* ``rename_credential_type`` — map a credential binding key.
* ``rename_field_mapping`` — remap field-mapping keys.

Connectors with bespoke migration needs can register a Python handler with
``register_migration_handler``; handlers receive a context dict and return a
dict with optional ``parameters``, ``credentials``, ``notes`` keys. No
connector-specific logic belongs in this module.
"""

from __future__ import annotations

import copy
from typing import Any, Callable

MigrationHandler = Callable[[dict[str, Any]], dict[str, Any]]

_HANDLERS: dict[tuple[str, str, str], MigrationHandler] = {}


def register_migration_handler(
    connector_key: str, from_version: str, to_version: str
) -> Callable[[MigrationHandler], MigrationHandler]:
    def _decorator(func: MigrationHandler) -> MigrationHandler:
        _HANDLERS[(connector_key, from_version, to_version)] = func
        return func

    return _decorator


def _rule_matches_operation(rule: dict[str, Any], operation: str | None) -> bool:
    expected = rule.get("operation")
    return not expected or expected == operation


def _rename_mapping_key(mapping: Any, old: str, new: str) -> Any:
    if isinstance(mapping, dict) and old in mapping and new not in mapping:
        updated = dict(mapping)
        updated[new] = updated.pop(old)
        return updated
    if isinstance(mapping, list):
        changed = False
        updated_list = []
        for item in mapping:
            if isinstance(item, dict):
                item = dict(item)
                for key in ("from", "source", "field", "source_field", "target", "target_field"):
                    if item.get(key) == old:
                        item[key] = new
                        changed = True
                for key in ("to", "target", "destination", "target_field"):
                    if item.get(key) == old:
                        item[key] = new
                        changed = True
            updated_list.append(item)
        return updated_list if changed else mapping
    return mapping


def apply_migration_descriptors(
    descriptors: list[dict[str, Any]] | None,
    *,
    parameters: dict[str, Any],
    credentials: dict[str, Any],
    operation: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Apply declared migration descriptors to one node configuration.

    Returns ``(new_parameters, new_credentials, applied)`` where ``applied``
    is a list of ``{id, reversible, external_side_effects, rules}`` entries.
    """
    params = copy.deepcopy(parameters or {})
    creds = copy.deepcopy(credentials or {})
    applied: list[dict[str, Any]] = []
    current_op = operation or (params.get("operation") if isinstance(params, dict) else None)
    for descriptor in descriptors or []:
        if not isinstance(descriptor, dict):
            continue
        rules = descriptor.get("rules") or []
        if not isinstance(rules, list):
            continue
        changed = False
        for rule in rules:
            if not isinstance(rule, dict):
                continue
            rule_type = str(rule.get("type") or "").strip()
            if rule_type == "rename_operation":
                if params.get("operation") == rule.get("from"):
                    params["operation"] = rule.get("to")
                    current_op = params["operation"]
                    changed = True
            elif rule_type == "rename_parameter":
                if not _rule_matches_operation(rule, current_op):
                    continue
                old = rule.get("from")
                new = rule.get("to")
                if old and new and old in params:
                    if new not in params:
                        params[new] = params.pop(old)
                    else:
                        params.pop(old, None)
                    changed = True
            elif rule_type == "set_parameter_default":
                if not _rule_matches_operation(rule, current_op):
                    continue
                name = rule.get("name")
                if name and (name not in params or params.get(name) in (None, "")):
                    params[name] = copy.deepcopy(rule.get("value"))
                    changed = True
            elif rule_type == "remove_parameter":
                if not _rule_matches_operation(rule, current_op):
                    continue
                name = rule.get("name")
                if name in params:
                    params.pop(name, None)
                    changed = True
            elif rule_type == "rename_credential_type":
                old = rule.get("from")
                new = rule.get("to")
                if old and new and old in creds:
                    if new not in creds:
                        creds[new] = creds.pop(old)
                    else:
                        creds.pop(old, None)
                    changed = True
            elif rule_type == "rename_field_mapping":
                if not _rule_matches_operation(rule, current_op):
                    continue
                old = rule.get("from")
                new = rule.get("to")
                if old and new:
                    for key in ("field_mappings", "mapping", "field_map", "fieldMapping"):
                        if key in params:
                            updated = _rename_mapping_key(params[key], old, new)
                            if updated is not params[key]:
                                params[key] = updated
                                changed = True
        if changed or descriptor.get("always_apply"):
            applied.append(
                {
                    "id": str(descriptor.get("id") or "migration"),
                    "description": str(descriptor.get("description") or ""),
                    "reversible": bool(descriptor.get("reversible", True)),
                    "external_side_effects": bool(descriptor.get("external_side_effects", False)),
                    "rules": rules,
                }
            )
    return params, creds, applied


def run_registered_handler(
    connector_key: str,
    from_version: str,
    to_version: str,
    context: dict[str, Any],
) -> dict[str, Any] | None:
    handler = _HANDLERS.get((connector_key, from_version, to_version))
    if handler is None:
        return None
    return handler(context)
