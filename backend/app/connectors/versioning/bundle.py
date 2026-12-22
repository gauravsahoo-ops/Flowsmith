"""Immutable source bundles for built-in connector versions.

A published built-in connector release must remain executable after the
application code moves on to a newer version. At publish (or baseline
bootstrap) time this module snapshots the connector implementation modules and
the constructor state of the connector instance into a self-contained bundle.
Loading a bundle materializes it into an isolated package under
``app/connectors/generated/versions/`` and restores the connector instance and
definition without touching the active registry entry.

Bundling is deliberately generic: connector modules and their local imports
(``app.connectors.*`` implementation modules and ``app.providers.*``) are
captured and their imports rewritten to the isolated package namespace.
"""

from __future__ import annotations

import ast
import dataclasses
import enum
import importlib
import inspect
import json
import re
import sys
from pathlib import Path
from typing import Any

from app.connectors.versioning.diff import parse_definition

BUNDLE_FORMAT = "flowsmith.builtin-bundle.v1"
_SAFE_PART = re.compile(r"[^A-Za-z0-9_]+")
_APP_ROOT = Path(__file__).resolve().parents[2]

_EXCLUDED_MODULES = frozenset(
    {
        "app.connectors",
        "app.providers",
        "app.connectors.registry",
        "app.connectors.naming",
        "app.connectors.openapi_emit",
        "app.connectors.openapi_import",
        "app.connectors.openapi_factory",
        "app.connectors.operations",
        "app.connectors.option_sources",
        "app.connectors.ownership",
        "app.connectors.versioning",
        "app.connectors.diagnostic_engine",
    }
)


class BundleCaptureError(RuntimeError):
    """The connector implementation cannot be captured into a bundle."""


class BundleLoadError(RuntimeError):
    """A stored connector bundle could not be materialized or loaded."""


def bundle_dir_name(connector_key: str, version: str) -> str:
    key = _SAFE_PART.sub("_", connector_key)[:48]
    ver = _SAFE_PART.sub("_", version)[:24]
    return f"builtin_{key}_{ver}"


def bundle_package_name(connector_key: str, version: str) -> str:
    return f"app.connectors.generated.versions.{bundle_dir_name(connector_key, version)}"


def is_builtin_bundle(source_json: Any) -> bool:
    return isinstance(source_json, dict) and source_json.get("format") == BUNDLE_FORMAT


def _versions_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "generated" / "versions"


def _is_bundle_candidate(module_name: str) -> bool:
    if module_name in _EXCLUDED_MODULES:
        return False
    if module_name.startswith("app.connectors."):
        rest = module_name[len("app.connectors."):]
        return not rest.startswith(("generated", "versioning", "_template"))
    if module_name.startswith("app.providers."):
        return True
    return False


def _module_path(module_name: str) -> Path | None:
    module = sys.modules.get(module_name)
    if module is None:
        try:
            module = importlib.import_module(module_name)
        except Exception:
            return None
    file = getattr(module, "__file__", None)
    if not file:
        return None
    path = Path(file).resolve()
    try:
        path.relative_to(_APP_ROOT)
    except ValueError:
        return None
    return path if path.suffix == ".py" and path.exists() else None


def _imported_local_modules(source: str) -> set[str]:
    names: set[str] = set()
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return names
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_bundle_candidate(alias.name):
                    names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if node.level == 0 and _is_bundle_candidate(module):
                names.add(module)
                for alias in node.names:
                    candidate = f"{module}.{alias.name}"
                    if _is_bundle_candidate(candidate):
                        names.add(candidate)
    return names


def _collect_modules(start_modules: list[str]) -> dict[str, str]:
    modules: dict[str, str] = {}
    pending = list(dict.fromkeys(start_modules))
    while pending:
        name = pending.pop(0)
        if name in modules or not _is_bundle_candidate(name):
            continue
        path = _module_path(name)
        if path is None:
            continue
        source = path.read_text(encoding="utf-8")
        modules[name] = source
        for dep in _imported_local_modules(source):
            if dep not in modules:
                pending.append(dep)
    return modules


def _flat_module_name(original: str) -> str:
    return "m_" + re.sub(r"[^A-Za-z0-9_]", "_", original)


def _rewrite_imports(source: str, mapping: dict[str, str]) -> str:
    rewritten = source
    for original in sorted(mapping, key=len, reverse=True):
        target = mapping[original]
        rewritten = re.sub(
            r"(\bfrom\s+)" + re.escape(original) + r"(?=\s+import\b)",
            lambda m, t=target: m.group(1) + t,
            rewritten,
        )
        rewritten = re.sub(
            r"(^\s*import\s+)" + re.escape(original) + r"(?=\s|,|$)",
            lambda m, t=target: m.group(1) + t,
            rewritten,
            flags=re.MULTILINE,
        )
        rewritten = re.sub(
            r"(,\s*)" + re.escape(original) + r"(?=\s*(?:,|$|as\b))",
            lambda m, t=target: m.group(1) + t,
            rewritten,
            flags=re.MULTILINE,
        )
    return rewritten


def _encode_value(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, enum.Enum):
        return {
            "__fs_type__": "enum",
            "module": type(value).__module__,
            "qualname": type(value).__qualname__,
            "value": _encode_value(value.value),
        }
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {
            "__fs_type__": "dataclass",
            "module": type(value).__module__,
            "qualname": type(value).__qualname__,
            "fields": {
                field.name: _encode_value(getattr(value, field.name))
                for field in dataclasses.fields(value)
            },
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return {
            "__fs_type__": type(value).__name__,
            "items": [_encode_value(item) for item in value],
        }
    if isinstance(value, dict):
        return {
            "__fs_type__": "dict",
            "items": [[_encode_value(k), _encode_value(v)] for k, v in value.items()],
        }
    raise BundleCaptureError(f"Cannot serialize value of type {type(value).__module__}.{type(value).__name__}.")


def _resolve_bundle_type(module_name: str, qualname: str, module_map: dict[str, str]) -> Any:
    if module_name in module_map:
        module = importlib.import_module(module_map[module_name])
    else:
        module = importlib.import_module(module_name)
    obj: Any = module
    for part in qualname.split("."):
        obj = getattr(obj, part)
    return obj


def _decode_value(value: Any, module_map: dict[str, str]) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if not isinstance(value, dict):
        return value
    marker = value.get("__fs_type__")
    if marker == "enum":
        cls = _resolve_bundle_type(value["module"], value["qualname"], module_map)
        return cls(_decode_value(value["value"], module_map))
    if marker == "dataclass":
        cls = _resolve_bundle_type(value["module"], value["qualname"], module_map)
        fields = {k: _decode_value(v, module_map) for k, v in (value.get("fields") or {}).items()}
        try:
            return cls(**fields)
        except Exception:
            obj = cls.__new__(cls)
            for key, item in fields.items():
                setattr(obj, key, item)
            return obj
    if marker == "dict":
        return {
            _decode_value(k, module_map): _decode_value(v, module_map)
            for k, v in value.get("items") or []
        }
    if marker in ("list", "tuple", "set", "frozenset"):
        items = [_decode_value(item, module_map) for item in value.get("items") or []]
        return {"list": list, "tuple": tuple, "set": set, "frozenset": frozenset}[marker](items)
    return value


def _attr_for_param(instance: Any, name: str) -> tuple[bool, Any]:
    candidates = (name, f"_{name}", f"__{name}")
    for candidate in candidates:
        if hasattr(instance, candidate):
            return True, getattr(instance, candidate)
    if name == "metadata" and hasattr(instance, "_metadata"):
        return True, instance._metadata
    return False, None


def _capture_constructor(instance: Any) -> dict[str, Any]:
    cls = type(instance)
    try:
        signature = inspect.signature(cls.__init__)
    except (TypeError, ValueError):
        return {"mode": "default"}
    params = list(signature.parameters.values())[1:]
    args: list[Any] = []
    kwargs: dict[str, Any] = {}
    for param in params:
        if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            continue
        present, value = _attr_for_param(instance, param.name)
        if not present:
            if param.default is not inspect.Parameter.empty:
                continue
            return {"mode": "state", "state": _encode_state(instance)}
        if param.default is not inspect.Parameter.empty and value == param.default:
            continue
        encoded = _encode_value(value)
        if param.kind is inspect.Parameter.KEYWORD_ONLY or param.kind is inspect.Parameter.POSITIONAL_OR_KEYWORD:
            kwargs[param.name] = encoded
        else:
            args.append(encoded)
    return {"mode": "construct", "args": args, "kwargs": kwargs}


def _encode_state(instance: Any) -> dict[str, Any]:
    state: dict[str, Any] = {}
    for key, value in vars(instance).items():
        try:
            state[key] = _encode_value(value)
        except BundleCaptureError:
            # Cached provider/client handles are recreated by the constructor
            # path; if we are forced into the state path, skip non-data attrs.
            continue
    if not state:
        raise BundleCaptureError("Connector instance has no serializable constructor or state.")
    return state


def capture_builtin_bundle(instance: Any, definition: Any) -> dict[str, Any]:
    """Capture a built-in connector instance as an immutable source bundle."""
    from app.connectors import ConnectorSDK

    if not isinstance(instance, ConnectorSDK):
        raise BundleCaptureError("Connector instance does not implement ConnectorSDK.")
    parsed = parse_definition(definition)
    class_module = type(instance).__module__
    if not class_module.startswith("app.connectors.") or class_module.startswith("app.connectors.generated"):
        raise BundleCaptureError(
            f"Connector class module '{class_module}' is not a bundled built-in implementation."
        )
    modules = _collect_modules([class_module])
    if class_module not in modules:
        raise BundleCaptureError(f"Could not locate source module '{class_module}'.")
    directory = bundle_dir_name(parsed.connector_key, parsed.connector_version)
    package = f"app.connectors.generated.versions.{directory}"
    flat_names = {original: _flat_module_name(original) for original in modules}
    rendered = {
        flat_names[original]: _rewrite_imports(
            source,
            {
                name: f"{package}.{flat_names[name]}"
                for name in modules
            },
        )
        for original, source in modules.items()
    }
    constructor = _capture_constructor(instance)
    entry = {
        "class_module": class_module,
        "class_qualname": type(instance).__qualname__,
        "class_flat": flat_names[class_module],
        "constructor": constructor,
    }
    return {
        "format": BUNDLE_FORMAT,
        "bundle_dir": directory,
        "package": package,
        "module_map": {original: f"{package}.{flat}" for original, flat in flat_names.items()},
        "modules": rendered,
        "entry": entry,
        "captured_at": None,
        "source_fingerprint": _fingerprint(modules),
    }


def _fingerprint(modules: dict[str, str]) -> str:
    import hashlib

    encoded = json.dumps(modules, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def materialize_builtin_bundle(source_json: dict[str, Any]) -> Path:
    if not is_builtin_bundle(source_json):
        raise BundleLoadError("Source artifact is not a built-in connector bundle.")
    directory_name = str(source_json.get("bundle_dir") or "")
    if not re.fullmatch(r"builtin_[A-Za-z0-9_]+", directory_name):
        raise BundleLoadError("Bundle directory name is invalid.")
    modules = source_json.get("modules")
    if not isinstance(modules, dict) or not modules:
        raise BundleLoadError("Bundle contains no modules.")
    base = _versions_dir()
    directory = base / directory_name
    base.mkdir(parents=True, exist_ok=True)
    (base / "__init__.py").touch(exist_ok=True)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "__init__.py").write_text("", encoding="utf-8")
    for filename, source in modules.items():
        if not isinstance(filename, str) or not re.fullmatch(r"[A-Za-z0-9_]+", filename):
            raise BundleLoadError("Bundle contains an unsafe module filename.")
        if not isinstance(source, str):
            raise BundleLoadError("Bundle module source must be text.")
        target = directory / f"{filename}.py"
        if not target.exists() or target.read_text(encoding="utf-8") != source:
            target.write_text(source, encoding="utf-8")
            # Reload if this process previously imported a different copy.
            sys.modules.pop(f"{source_json.get('package')}.{filename}", None)
    sys.modules.pop(str(source_json.get("package") or ""), None)
    return directory


def load_builtin_bundle(
    source_json: dict[str, Any], definition_json: dict[str, Any]
) -> tuple[Any, Any]:
    if not is_builtin_bundle(source_json):
        raise BundleLoadError("Source artifact is not a built-in connector bundle.")
    directory = materialize_builtin_bundle(source_json)
    package = str(source_json.get("package") or "")
    raw_module_map = source_json.get("module_map")
    module_map: dict[str, str] = raw_module_map if isinstance(raw_module_map, dict) else {}
    raw_entry = source_json.get("entry")
    entry: dict[str, Any] = raw_entry if isinstance(raw_entry, dict) else {}
    versions_dir = str(directory.parent)
    if versions_dir not in sys.path:
        sys.path.insert(0, versions_dir)
    try:
        importlib.invalidate_caches()
        importlib.import_module(package)
        class_module = importlib.import_module(f"{package}.{entry.get('class_flat')}")
        cls: Any = class_module
        for part in str(entry.get("class_qualname") or "").split("."):
            if not part:
                raise BundleLoadError("Bundle entry class qualname is empty.")
            cls = getattr(cls, part)
        raw_constructor = entry.get("constructor")
        constructor: dict[str, Any] = raw_constructor if isinstance(raw_constructor, dict) else {}
        mode = constructor.get("mode", "default")
        if mode == "default":
            instance = cls()
        elif mode == "construct":
            args = [_decode_value(v, module_map) for v in constructor.get("args") or []]
            kwargs = {
                key: _decode_value(value, module_map)
                for key, value in (constructor.get("kwargs") or {}).items()
            }
            instance = cls(*args, **kwargs)
        elif mode == "state":
            instance = cls.__new__(cls)
            state = {
                key: _decode_value(value, module_map)
                for key, value in (constructor.get("state") or {}).items()
            }
            for key, value in state.items():
                setattr(instance, key, value)
            if not hasattr(instance, "status"):
                instance.status = "initialized"
            if not hasattr(instance, "_metadata"):
                instance._metadata = {}
        else:
            raise BundleLoadError(f"Unknown bundle constructor mode '{mode}'.")
        definition = parse_definition(definition_json)
        try:
            instance.version = definition.connector_version
        except Exception:
            pass
        return instance, definition
    except BundleLoadError:
        raise
    except Exception as exc:
        raise BundleLoadError(f"Could not load connector bundle: {exc}") from exc
    finally:
        try:
            sys.path.remove(versions_dir)
        except ValueError:
            pass
