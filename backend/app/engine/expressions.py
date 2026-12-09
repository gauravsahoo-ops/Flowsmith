"""Safe `{{ }}` expression evaluator with arithmetic, string, and array ops.

Supported expressions:
  {{ $json.field }}              -> value from the first input item
  {{ $json.field.nested }}       -> nested dot-path traversal
  {{ $json.items[0] }}           -> array index access
  {{ $json.items.length }}       -> array length
  {{ $node.<id>.json.field }}    -> value from a specific node's output
  {{ $cred.<type>.<field> }}     -> value from the node's resolved credential
  {{ $workflow.id }}             -> workflow id
  {{ $execution.id }}            -> execution id
  {{ $now }}                     -> current ISO timestamp

Arithmetic:  {{ $json.a + $json.b }}, {{ $json.x * 2 }}, {{ $json.y - 1 }}
String ops:  {{ $json.name | upper }}, {{ $json.name | lower }}, {{ $json.name | length }}
             {{ $json.name | trim }}, {{ $json.text | replace("old", "new") }}
             {{ $json.name | contains("ali") }}
Comparisons: {{ $json.status == "active" }}, {{ $json.count > 5 }}
             {{ $json.x != null }}, {{ $json.a <= 10 }}
Logical:     {{ $json.a && $json.b }}, {{ $json.a || $json.b }}, {{ !$json.a }}
Ternary:     {{ $json.status == "active" ? "Yes" : "No" }}
Coalesce:    {{ $json.fallback ?? "default" }}

Security rules (spec 30): pure evaluator. No eval, no exec, no imports,
no shell, no filesystem. Unresolvable expressions are left intact.
"""

from __future__ import annotations

import operator
import re
from datetime import datetime, timezone
from typing import Any

_EXPR_RE = re.compile(r"\{\{\s*(.+?)\s*\}\}")
_INDEX_RE = re.compile(r"^(.+)\[(\d+)\]$")
_SEGMENT_RE = re.compile(r"^([^\[\]]+)((?:\[[^\]\[]*\])*)$")
_BRACKET_RE = re.compile(r"\[([^\]\[]*)\]")
_DUNDER_RE = re.compile(r"^__.*__$")
MAX_PATH_DEPTH = 32
_PIPE_RE = re.compile(r"^(.+?)\s*\|\s*(\w+)(?:\(([^)]*)\))?$")
_COMPARE_RE = re.compile(
    r"^(.+?)\s*(==|!=|>=|<=|>|<)\s*(.+)$"
)
_LOGIC_RE = re.compile(
    r"^(.+?)\s*(&&|\|\|)\s*(.+)$"
)
_NEGATE_RE = re.compile(r"^!\s*(.+)$"
)
_COALESCE_RE = re.compile(r"^(.+?)\s*\?\?\s*(.+)$"
)
_TERNARY_RE = re.compile(
    r"^(.+?)\s*\?\s*(.+?)\s*:\s*(.+)$"
)
_ARITH_RE = re.compile(
    r"^(.+?)\s*([+\-*/%])\s*(.+)$"
)
# Named node reference: $('Node Name').item.json.field, $('Node Name').first.json.field, or $('Node Name').json.field
_NAMED_NODE_RE = re.compile(
    r"\$\(\s*['\"](.+?)['\"]\s*\)"
    r"(?:\s*\.\s*(?:item(?:\(\d*\))?|first(?:\(\))?))?"
    r"\s*\.\s*"
)

_ARITH_OPS = {
    "+": operator.add,
    "-": operator.sub,
    "*": operator.mul,
    "/": operator.truediv,
    "%": operator.mod,
}


def _lookup(path: str, context: dict[str, Any]) -> Any:
    """Resolve a dotted path with optional array index, e.g. 'items[0]' or 'a.b[2]'."""
    clean_path = path.replace("?.", ".").replace("?[", "[")
    # Check for array index at the end
    idx_match = _INDEX_RE.match(clean_path)
    if idx_match:
        base_path = idx_match.group(1)
        idx = int(idx_match.group(2))
        value = _resolve_path(base_path, context)
        if isinstance(value, list) and 0 <= idx < len(value):
            return value[idx]
        return None
    return _resolve_path(clean_path, context)


def _split_path_segments(path: str) -> list[str]:
    """Split path on '.' while preserving dots inside brackets [...] or quotes."""
    parts: list[str] = []
    current: list[str] = []
    in_bracket = False
    in_quote = None
    for ch in path:
        if in_quote:
            if ch == in_quote:
                in_quote = None
            current.append(ch)
        elif ch in ('"', "'") and in_bracket:
            in_quote = ch
            current.append(ch)
        elif ch == '[':
            in_bracket = True
            current.append(ch)
        elif ch == ']':
            in_bracket = False
            current.append(ch)
        elif ch == '.' and not in_bracket:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    if current:
        parts.append("".join(current))
    return parts


def _path_keys(path: str) -> list[Any] | None:
    """Tokenize 'a.b[0]["My Node"].c' into ['a','b',0,'My Node','c'].

    Returns None for malformed paths, unsafe (dunder) keys, or paths
    deeper than MAX_PATH_DEPTH * 2 segments.
    """
    clean_path = path.replace("?.", ".").replace("?[", "[")
    # Normalize unquoted $node.<name with spaces/symbols>.json to bracket syntax
    if clean_path.startswith("$node.") and not clean_path.startswith("$node["):
        unquoted_match = re.match(r"^\$node\.([^\[\]]+?)\.(json|item|first)(.*)$", clean_path)
        if unquoted_match:
            n_name, n_prop, n_rest = unquoted_match.group(1), unquoted_match.group(2), unquoted_match.group(3)
            if any(c in n_name for c in (" ", "&", "-", ".")):
                clean_path = f'$node["{n_name}"].{n_prop}{n_rest}'

    parts = _split_path_segments(clean_path)
    if not parts or len(parts) > MAX_PATH_DEPTH * 2:
        return None
    keys: list[Any] = []
    for part in parts:
        m = _SEGMENT_RE.match(part)
        if not m:
            return None
        base, brackets = m.group(1), m.group(2)
        if base:
            keys.append(base)
        if brackets:
            for tok in _BRACKET_RE.findall(brackets):
                tok = tok.strip()
                if re.fullmatch(r"-?\d+", tok):
                    keys.append(int(tok))
                elif len(tok) >= 2 and tok[0] in "\"'" and tok[-1] == tok[0]:
                    inner = tok[1:-1]
                    if _DUNDER_RE.match(inner):
                        return None
                    keys.append(inner)
                else:
                    if _DUNDER_RE.match(tok):
                        return None
                    keys.append(tok)
    if any(isinstance(k, str) and _DUNDER_RE.match(k) for k in keys):
        return None
    return keys


def _resolve_path(path: str, context: dict[str, Any]) -> Any:
    """Resolve a dotted/bracketed path against context.

    Supports nested fields, arrays (numeric index), quoted string keys
    ($node["My Node"].json), and `.length` on lists. Dunder keys are
    refused and depth is capped for safety.
    """
    keys = _path_keys(path)
    if not keys:
        return None
    root, rest = keys[0], keys[1:]
    if not isinstance(root, str):
        return None
    value = context.get(root)
    if value is None:
        return None
    for key in rest[:MAX_PATH_DEPTH]:
        if isinstance(key, int):
            if isinstance(value, list) and 0 <= key < len(value):
                value = value[key]
            else:
                return None
        elif isinstance(key, str) and key == "length" and isinstance(value, list):
            value = len(value)
        elif isinstance(value, dict):
            val = value.get(key)
            if val is None and "json" in value and isinstance(value["json"], dict):
                val = value["json"].get(key)
            value = val
        else:
            return None
        if value is None:
            return None
    return value


def _coerce(rendered: str) -> Any:
    """Try to convert a fully-rendered scalar back to its native type.

    Fast-path order (most common first):
    1. Non-numeric strings (vast majority) -> skip int/float attempts entirely
    2. Boolean / null literals
    3. Integer (only if string is all digits / starts with - and digits)
    4. Float (only if string contains a decimal point or exponent marker)
    """
    if not rendered:
        return rendered
    lowered = rendered.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered == "null":
        return None
    # Fast-path: skip numeric conversion for strings that obviously cannot be numbers
    first_ch = rendered[0]
    might_be_numeric = first_ch.isdigit() or (first_ch in "-+" and len(rendered) > 1)
    if not might_be_numeric:
        return rendered
    # Integer fast-path: only try int() when no decimal point or exponent present
    if "." not in rendered and "e" not in lowered:
        try:
            return int(rendered)
        except ValueError:
            pass
    # Float: only try when a decimal point or exponent is present
    if "." in rendered or "e" in lowered:
        try:
            return float(rendered)
        except ValueError:
            pass
    return rendered


def _to_number(val: Any) -> float | None:
    """Convert a value to a number if possible."""
    if isinstance(val, (int, float)):
        return float(val)
    if isinstance(val, str):
        try:
            return float(val)
        except ValueError:
            return None
    return None


def _parse_pipe_args(args_str: str) -> list[str]:
    """Parse comma-separated pipe arguments while respecting quotes."""
    raw = (args_str or "").strip()
    if not raw:
        return []
    args: list[str] = []
    cur: list[str] = []
    quote: str | None = None
    for ch in raw:
        if quote:
            if ch == quote:
                quote = None
            else:
                cur.append(ch)
        elif ch in ("'", '"'):
            quote = ch
        elif ch == ",":
            args.append("".join(cur).strip())
            cur = []
        else:
            cur.append(ch)
    if cur or raw.endswith(","):
        args.append("".join(cur).strip())
    return args


def _apply_pipe(func_name: str, value: Any, args_str: str = "") -> Any:
    """Apply a pipe operation to a value (strings, collections, numbers, encoding, dates)."""
    if func_name == "typeof":
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "boolean"
        if isinstance(value, (int, float)):
            return "number"
        if isinstance(value, str):
            return "string"
        if isinstance(value, list):
            return "array"
        if isinstance(value, dict):
            return "object"
        return "unknown"

    args = _parse_pipe_args(args_str)
    if func_name == "default":
        if value is None or value == "":
            return args[0] if args else ""
        return value

    if value is None:
        return None

    if func_name == "int":
        try:
            return int(float(value))  # "3.0" -> 3, rejects junk via ValueError below
        except (TypeError, ValueError):
            return None
    if func_name == "float":
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if func_name == "bool":
        return bool(value)
    if func_name in ("json", "to_json"):
        import json

        return json.dumps(value, ensure_ascii=False, default=str)
    if func_name == "parse_json":
        import json

        if isinstance(value, (dict, list)):
            return value
        try:
            return json.loads(str(value))
        except ValueError:
            return None
    if func_name == "length":
        if isinstance(value, (list, dict, tuple, set)):
            return len(value)
        return len(str(value))
    if func_name == "first":
        if isinstance(value, (list, tuple)):
            return value[0] if value else None
        s_val = str(value)
        return s_val[0] if s_val else None
    if func_name == "last":
        if isinstance(value, (list, tuple)):
            return value[-1] if value else None
        s_val = str(value)
        return s_val[-1] if s_val else None
    if func_name == "reverse":
        if isinstance(value, (list, tuple)):
            return list(reversed(value))
        return str(value)[::-1]
    if func_name == "unique":
        if isinstance(value, (list, tuple)):
            import json

            out: list[Any] = []
            seen: set[str] = set()
            for item in value:
                key = json.dumps(item, sort_keys=True, default=str)
                if key not in seen:
                    seen.add(key)
                    out.append(item)
            return out
        return value
    if func_name == "keys":
        return list(value.keys()) if isinstance(value, dict) else []
    if func_name == "values":
        return list(value.values()) if isinstance(value, dict) else []
    if func_name == "join":
        sep = args[0] if args else ","
        if isinstance(value, (list, tuple)):
            return sep.join(str(x) for x in value)
        return str(value)
    if func_name == "round":
        num = _to_number(value)
        if num is None:
            return None
        if args:
            try:
                ndigits = int(args[0])
                return round(num, ndigits)
            except ValueError:
                pass
        return int(round(num))
    if func_name == "abs":
        num = _to_number(value)
        if num is None:
            return None
        res = abs(num)
        return int(res) if res == int(res) else res

    s = str(value)
    if func_name == "upper":
        return s.upper()
    if func_name == "lower":
        return s.lower()
    if func_name == "trim":
        return s.strip()
    if func_name == "split":
        sep = args[0] if args else ","
        return s.split(sep)
    if func_name == "contains":
        arg = args[0] if args else args_str.strip().strip("\"'")
        return arg in s
    if func_name == "replace":
        if len(args) >= 2:
            return s.replace(args[0], args[1])
        return s
    if func_name == "slugify":
        slug = re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")
        return slug
    if func_name == "url_encode":
        from urllib.parse import quote_plus

        return quote_plus(s)
    if func_name == "base64_encode":
        import base64

        return base64.b64encode(s.encode("utf-8")).decode("ascii")
    if func_name == "base64_decode":
        import base64

        try:
            return base64.b64decode(s.encode("ascii")).decode("utf-8")
        except Exception:
            return None
    if func_name == "sha256":
        import hashlib

        return hashlib.sha256(s.encode("utf-8")).hexdigest()
    if func_name == "format_date":
        fmt = args[0] if args else "%Y-%m-%d"
        try:
            num_ts = float(s) if re.fullmatch(r"-?\d+(?:\.\d+)?", s.strip()) else None
            if num_ts is not None:
                dt_obj = datetime.fromtimestamp(num_ts, tz=timezone.utc)
            else:
                dt_obj = datetime.fromisoformat(s.replace("Z", "+00:00"))
            return dt_obj.strftime(fmt)
        except Exception:
            return s
    return s


def build_node_name_map(nodes: Any) -> dict[str, str]:
    """Build a comprehensive mapping of all names, labels, types, and IDs to node_id.

    Accepts:
      - list of node dicts or WorkflowNode objects
      - dict of nid -> GraphNode (executor graph) or nid -> dict

    Priority order:
      Generic types / registry names -> explicit name -> custom settings.label -> node_id
      (Custom labels and node_id have top priority so they are never overshadowed by generic types).
    """
    name_map: dict[str, str] = {}
    if not nodes:
        return name_map

    node_list: list[Any] = []
    if isinstance(nodes, dict):
        for nid, val in nodes.items():
            if hasattr(val, "node"):
                node_list.append(val.node)
            else:
                node_list.append(val)
    elif isinstance(nodes, list):
        node_list = list(nodes)

    try:
        from app.nodes.registry import NODE_REGISTRY
    except ImportError:
        NODE_REGISTRY = {}

    for n in node_list:
        if isinstance(n, dict):
            nid = n.get("id", "")
            raw_data = n.get("data")
            data_obj: dict = raw_data if isinstance(raw_data, dict) else {}
            raw_inner = data_obj.get("node")
            inner_node: dict = raw_inner if isinstance(raw_inner, dict) else {}
            ntype = inner_node.get("type") or n.get("type", "")
            explicit_name = n.get("name", "") or inner_node.get("name", "")
            settings_obj = n.get("settings") or inner_node.get("settings") or {}
            custom_label = settings_obj.get("label") or data_obj.get("label") or ""
        else:
            nid = getattr(n, "id", "")
            ntype = getattr(n, "type", "")
            explicit_name = getattr(n, "name", "")
            settings_obj = getattr(n, "settings", {}) or {}
            if isinstance(settings_obj, dict):
                custom_label = settings_obj.get("label", "")
            else:
                custom_label = getattr(settings_obj, "label", "") or ""

        node_cls = NODE_REGISTRY.get(ntype) if NODE_REGISTRY else None
        reg_name = getattr(node_cls, "display_name", "") if node_cls else ""

        # Candidates in ascending priority order (lowest priority first, highest overwrites)
        candidates: list[str] = []
        if ntype in ("flowsmith.data_load", "csv_parser", "data_load", "csv"):
            candidates.extend(["CSV Parser", "CSV Parser & Schema Validator", "Data Load"])
        if ntype:
            candidates.append(ntype)
        if reg_name:
            candidates.append(reg_name)
        if explicit_name:
            candidates.append(explicit_name)
        if custom_label:
            candidates.append(custom_label)
        if nid:
            candidates.append(nid)

        for c in candidates:
            if not c:
                continue
            c_str = c.strip()
            if not c_str:
                continue
            name_map[c_str] = nid
            name_map[c_str.lower()] = nid
            name_map[c_str.replace(" ", "")] = nid
            name_map[c_str.lower().replace(" ", "")] = nid
            name_map[c_str.lower().replace(" ", "_")] = nid
            name_map[c_str.lower().replace("-", "_")] = nid

    return name_map


def build_context(
    input_items: list[dict[str, Any]],
    node_results: dict[str, dict[str, list[dict[str, Any]]]],
    workflow_id: str,
    execution_id: str,
    credentials: dict[str, Any] | None = None,
    env_vars: dict[str, str] | None = None,
    node_name_map: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Build expression context.

    Args:
        node_name_map: Optional mapping of display_name -> node_id for
                       named ``$('Node Name')`` expressions.
    """
    first = input_items[0] if input_items else {}
    node_ctx: dict[str, Any] = {}
    for node_id, by_handle in node_results.items():
        items = []
        if isinstance(by_handle, dict):
            for h in ("main", "true", "false", "default", "0", "1", "success"):
                if by_handle.get(h):
                    items = by_handle[h]
                    break
            if not items:
                for val in by_handle.values():
                    if isinstance(val, list) and val:
                        items = val
                        break
        elif isinstance(by_handle, list):
            items = by_handle

        first_item = items[0] if items and isinstance(items, list) else None
        if isinstance(first_item, dict) and "json" in first_item and isinstance(first_item["json"], dict):
            first_item = first_item["json"]
        node_ctx[node_id] = {"json": first_item}

    # Populate alias names in node_ctx so $node["Login Api"] or $node.Login Api works directly
    if node_name_map:
        for alias, target_id in node_name_map.items():
            if target_id in node_ctx and alias not in node_ctx:
                node_ctx[alias] = node_ctx[target_id]

    return {
        "$json": first,
        "$node": node_ctx,
        "$cred": credentials or {},
        "$env": env_vars or {},
        "$workflow": {"id": workflow_id},
        "$execution": {"id": execution_id},
        "$now": datetime.now(timezone.utc).isoformat(),
        "_node_name_map": node_name_map or {},
    }


def _edit_distance(a: str, b: str) -> int:
    """Levenshtein edit distance between two strings (for fuzzy name matching)."""
    if len(a) < len(b):
        return _edit_distance(b, a)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a):
        curr = [i + 1]
        for j, cb in enumerate(b):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j + 1] + 1, curr[j] + 1, prev[j] + cost))
        prev = curr
    return prev[-1]


def _convert_named_node_expressions(expr: str, context: dict[str, Any]) -> str:
    """Convert named node $('Node Name').item.json.field to $node.id.json.field."""
    name_map = context.get("_node_name_map", {})
    if not name_map:
        return expr

    def _replace_named(m: re.Match) -> str:
        node_name = m.group(1).strip()
        # 1. Exact match
        node_id = name_map.get(node_name) or name_map.get(node_name.lower())
        if not node_id:
            # 2. Match without spaces or with underscores
            node_id = (
                name_map.get(node_name.replace(" ", ""))
                or name_map.get(node_name.lower().replace(" ", ""))
                or name_map.get(node_name.lower().replace(" ", "_"))
            )
        if not node_id:
            # 3. Case-insensitive scan
            lower_name = node_name.lower()
            for key, val in name_map.items():
                if key.lower() == lower_name:
                    node_id = val
                    break
        if not node_id:
            # 4. Fuzzy match: find closest name (edit distance <= 3)
            lower_name = node_name.lower()
            best_dist = 4  # max threshold
            for key, val in name_map.items():
                dist = _edit_distance(key.lower(), lower_name)
                if dist < best_dist:
                    best_dist = dist
                    node_id = val
            if best_dist > 3:
                node_id = None  # too far, don't match
        target = node_id or node_name
        if any(c in target for c in (".", " ", "-", "&")):
            return f'$node["{target}"].'
        return f"$node.{target}."

    return _NAMED_NODE_RE.sub(_replace_named, expr)


def resolve(value: Any, context: dict[str, Any]) -> Any:
    """Resolve expressions in a parameter value (recurses dicts/lists)."""
    if isinstance(value, str):
        if not _EXPR_RE.search(value):
            return value
        # Convert $('Node Name').item.json.field to $node.id.json.field
        value = _convert_named_node_expressions(value, context)
        # Strip leading '=' used in assignment expressions (e.g. "={{$json.x}}")
        stripped = value
        if value.lstrip().startswith("={"):
            stripped = value.lstrip()[1:]
        rendered = _EXPR_RE.sub(lambda m: _render(m.group(1), context), stripped)
        if rendered != stripped:
            match = _EXPR_RE.fullmatch(stripped.strip())
            if match:
                raw_val = _eval_expr(match.group(1), context)
                if raw_val is not None and not isinstance(raw_val, str):
                    return raw_val
                return _coerce(rendered)
        return rendered
    if isinstance(value, dict):
        return {k: resolve(v, context) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve(v, context) for v in value]
    return value


def _render(expr: str, context: dict[str, Any]) -> str:
    """Render a single expression to string."""
    expr = expr.strip()

    # 1. Ternary: cond ? a : b
    ternary_m = _TERNARY_RE.match(expr)
    if ternary_m:
        cond_str = ternary_m.group(1).strip()
        true_expr = ternary_m.group(2).strip()
        false_expr = ternary_m.group(3).strip()
        cond_val = _eval_expr(cond_str, context)
        chosen = true_expr if cond_val else false_expr
        result = _eval_expr(chosen, context)
        return str(result) if result is not None else ""

    # 2. Coalesce: a ?? b
    coalesce_m = _COALESCE_RE.match(expr)
    if coalesce_m:
        left_str = coalesce_m.group(1).strip()
        right_str = coalesce_m.group(2).strip()
        left_val = _eval_expr(left_str, context)
        if left_val is not None:
            return str(left_val)
        right_val = _eval_expr(right_str, context)
        return str(right_val) if right_val is not None else ""

    # 3. Logical OR: a || b
    or_m = _LOGIC_RE.match(expr)
    if or_m and or_m.group(2) == "||":
        left_val = _eval_expr(or_m.group(1).strip(), context)
        if left_val:
            return str(left_val)
        right_val = _eval_expr(or_m.group(3).strip(), context)
        return str(right_val) if right_val is not None else ""

    # 4. Logical AND: a && b
    and_m = _LOGIC_RE.match(expr)
    if and_m and and_m.group(2) == "&&":
        left_val = _eval_expr(and_m.group(1).strip(), context)
        if not left_val:
            return str(left_val) if left_val is not None else ""
        right_val = _eval_expr(and_m.group(3).strip(), context)
        return str(right_val) if right_val is not None else ""

    # 5. Negation: !a
    negate_m = _NEGATE_RE.match(expr)
    if negate_m:
        inner_val = _eval_expr(negate_m.group(1).strip(), context)
        return str(not inner_val)

    # 6. Comparison: ==, !=, >, <, >=, <=
    cmp_m = _COMPARE_RE.match(expr)
    if cmp_m:
        left_val = _eval_expr(cmp_m.group(1).strip(), context)
        op_str = cmp_m.group(2)
        right_val = _eval_expr(cmp_m.group(3).strip(), context)
        result = _compare(left_val, op_str, right_val)
        return str(result)

    # 7. Arithmetic: +, -, *, /, %
    arith_m = _ARITH_RE.match(expr)
    if arith_m:
        left_val = _eval_expr(arith_m.group(1).strip(), context)
        op_char = arith_m.group(2)
        right_val = _eval_expr(arith_m.group(3).strip(), context)
        result = _arith(op_char, left_val, right_val)
        if result is not None:
            return str(result)

    # 8. Pipe operations: value | func(args)
    pipe_m = _PIPE_RE.match(expr)
    if pipe_m:
        base_path = pipe_m.group(1).strip()
        func_name = pipe_m.group(2)
        args_str = pipe_m.group(3) or ""
        # Check if base_path is a pipe chain
        inner_val = _eval_expr(base_path, context)
        return str(_apply_pipe(func_name, inner_val, args_str))

    # 9. Simple path lookup
    resolved = _lookup(expr, context)
    if resolved is None:
        if "?." in expr or "?[" in expr:
            return ""
        return f"{{{{ {expr} }}}}"
    return str(resolved)


def _eval_expr(expr: str, context: dict[str, Any]) -> Any:
    """Evaluate an expression and return its Python value (not string-rendered)."""
    expr = expr.strip()

    # Handle quoted string literals: "hello" or 'hello'
    if len(expr) >= 2 and expr[0] in ('"', "'") and expr[-1] == expr[0]:
        return expr[1:-1]

    # Handle numeric literals
    try:
        return int(expr)
    except ValueError:
        pass
    try:
        return float(expr)
    except ValueError:
        pass

    # Handle boolean/null literals
    if expr == "true":
        return True
    if expr == "false":
        return False
    if expr == "null":
        return None

    # Ternary
    ternary_m = _TERNARY_RE.match(expr)
    if ternary_m:
        cond_val = _eval_expr(ternary_m.group(1).strip(), context)
        if cond_val:
            return _eval_expr(ternary_m.group(2).strip(), context)
        return _eval_expr(ternary_m.group(3).strip(), context)

    # Coalesce
    coalesce_m = _COALESCE_RE.match(expr)
    if coalesce_m:
        left_val = _eval_expr(coalesce_m.group(1).strip(), context)
        if left_val is not None:
            return left_val
        return _eval_expr(coalesce_m.group(2).strip(), context)

    # Logical OR
    or_m = _LOGIC_RE.match(expr)
    if or_m and or_m.group(2) == "||":
        left_val = _eval_expr(or_m.group(1).strip(), context)
        if left_val:
            return left_val
        return _eval_expr(or_m.group(3).strip(), context)

    # Logical AND
    and_m = _LOGIC_RE.match(expr)
    if and_m and and_m.group(2) == "&&":
        left_val = _eval_expr(and_m.group(1).strip(), context)
        if not left_val:
            return left_val
        return _eval_expr(and_m.group(3).strip(), context)

    # Negation
    negate_m = _NEGATE_RE.match(expr)
    if negate_m:
        inner_val = _eval_expr(negate_m.group(1).strip(), context)
        return not inner_val

    # Comparison
    cmp_m = _COMPARE_RE.match(expr)
    if cmp_m:
        left_val = _eval_expr(cmp_m.group(1).strip(), context)
        op_str = cmp_m.group(2)
        right_val = _eval_expr(cmp_m.group(3).strip(), context)
        return _compare(left_val, op_str, right_val)

    # Arithmetic
    arith_m = _ARITH_RE.match(expr)
    if arith_m:
        left_val = _eval_expr(arith_m.group(1).strip(), context)
        op_char = arith_m.group(2)
        right_val = _eval_expr(arith_m.group(3).strip(), context)
        return _arith(op_char, left_val, right_val)

    # Pipe operations
    pipe_m = _PIPE_RE.match(expr)
    if pipe_m:
        base_path = pipe_m.group(1).strip()
        func_name = pipe_m.group(2)
        args_str = pipe_m.group(3) or ""
        inner_val = _eval_expr(base_path, context)
        return _apply_pipe(func_name, inner_val, args_str)

    # Simple path lookup
    return _lookup(expr, context)


def _compare(left: Any, op: str, right: Any) -> bool:
    """Compare two values with the given operator."""
    # Handle None comparisons specially
    if left is None or right is None:
        if op == "==":
            return left == right
        if op == "!=":
            return left != right
        return False

    # Try numeric comparison
    left_num = _to_number(left)
    right_num = _to_number(right)
    if left_num is not None and right_num is not None:
        if op == "==":
            return left_num == right_num
        if op == "!=":
            return left_num != right_num
        if op == ">":
            return left_num > right_num
        if op == "<":
            return left_num < right_num
        if op == ">=":
            return left_num >= right_num
        if op == "<=":
            return left_num <= right_num

    # String comparison
    left_str = str(left) if left is not None else ""
    right_str = str(right) if right is not None else ""
    if op == "==":
        return left_str == right_str
    if op == "!=":
        return left_str != right_str
    if op == ">":
        return left_str > right_str
    if op == "<":
        return left_str < right_str
    if op == ">=":
        return left_str >= right_str
    if op == "<=":
        return left_str <= right_str

    return False


def _arith(op: str, left: Any, right: Any) -> Any:
    """Perform arithmetic on two values."""
    func = _ARITH_OPS.get(op)
    if func is None:
        return None
    left_num = _to_number(left)
    right_num = _to_number(right)
    if left_num is None or right_num is None:
        return None
    if op in ("/", "%") and right_num == 0:
        return None  # avoid division by zero
    try:
        result = func(left_num, right_num)
        # Return int if result is a whole number
        if isinstance(result, float) and result == int(result):
            return int(result)
        return result
    except (ValueError, OverflowError):
        return None


def interpolate(template: str, base_item: dict[str, Any] | None = None, env_vars: dict[str, str] | None = None) -> Any:
    """Convenience helper to interpolate {{ ... }} expressions against an item and env."""
    context: dict[str, Any] = {
        "$json": (base_item or {}).get("json", base_item or {}),
        "$env": env_vars or {},
    }
    return resolve(template, context)

