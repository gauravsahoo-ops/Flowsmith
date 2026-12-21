"""Google Analytics 4 request building and parameter schemas.

The native Google Analytics connector intentionally keeps the raw ``params`` /
``body`` envelopes so arbitrary GA4 Data API payloads keep working. This module
adds a guided layer on top:

* declarative field schemas for the FlowSmith node form (property picker,
  metric/dimension pickers, date ranges, filters, ordering, pagination);
* a deterministic converter from those friendly fields into an official GA4
  Data API request body;
* auto-pagination metadata used by the connector runtime.

Only GA4 Data API v1beta request shapes supported by the public Google API are
produced. No values are invented when the caller provides a raw body.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

GA4_REPORT_OPERATIONS = frozenset({"run_report", "run_realtime_report"})

GA4_REPORT_FIELDS = frozenset(
    {
        "date_range",
        "start_date",
        "end_date",
        "metrics",
        "dimensions",
        "limit",
        "offset",
        "return_all",
        "keep_empty_rows",
        "metric_aggregations",
        "dimension_filter_logic",
        "dimension_filters",
        "metric_filter_logic",
        "metric_filters",
        "order_by",
        "currency_code",
        "return_property_quota",
    }
)

GA4_REALTIME_FIELDS = frozenset(
    {
        "metrics",
        "dimensions",
        "limit",
        "offset",
        "return_all",
        "metric_aggregations",
        "dimension_filter_logic",
        "dimension_filters",
        "metric_filter_logic",
        "metric_filters",
        "order_by",
        "return_property_quota",
    }
)

GA4_STRUCTURED_FIELDS = GA4_REPORT_FIELDS | GA4_REALTIME_FIELDS

DATE_RANGE_PRESETS = (
    "last_7_days",
    "last_14_days",
    "last_28_days",
    "last_30_days",
    "last_90_days",
    "today",
    "yesterday",
    "last_complete_week",
    "last_complete_month",
    "custom",
)

DIMENSION_FILTER_TYPES = ("string", "in_list", "numeric")
METRIC_FILTER_TYPES = ("numeric", "between")
STRING_MATCH_TYPES = (
    "EXACT",
    "CONTAINS",
    "BEGINS_WITH",
    "ENDS_WITH",
    "FULL_REGEXP",
    "PARTIAL_REGEXP",
)
NUMERIC_OPERATIONS = (
    "EQUAL",
    "GREATER_THAN",
    "GREATER_THAN_OR_EQUAL",
    "LESS_THAN",
    "LESS_THAN_OR_EQUAL",
)
METRIC_AGGREGATIONS = ("TOTAL", "MINIMUM", "MAXIMUM")
DIMENSION_ORDER_TYPES = (
    "ALPHANUMERIC",
    "CASE_INSENSITIVE_ALPHANUMERIC",
    "NUMERIC",
)

DEFAULT_DATE_RANGE = "last_7_days"
DEFAULT_METRICS = ["activeUsers"]
DEFAULT_LIMIT = 10000
MAX_LIMIT = 250000
MAX_AUTO_PAGES = 100


def _mirror_field(
    *,
    title: str,
    description: str,
    field_type: str = "string",
    default: Any = None,
    enum: list[str] | None = None,
    items: dict[str, Any] | None = None,
    minimum: int | None = None,
    maximum: int | None = None,
    placeholder: str = "",
) -> dict[str, Any]:
    """Build a JSON Schema property that the executor mirrors into params."""
    prop: dict[str, Any] = {
        "type": field_type,
        "title": title,
        "description": description,
        "x-mirror-into-params": True,
    }
    if default is not None:
        prop["default"] = default
    if enum is not None:
        prop["enum"] = list(enum)
    if items is not None:
        prop["items"] = items
    if minimum is not None:
        prop["minimum"] = minimum
    if maximum is not None:
        prop["maximum"] = maximum
    if placeholder:
        prop["placeholder"] = placeholder
    return prop


def ga4_property_field() -> dict[str, Any]:
    return {
        "property_id": _mirror_field(
            title="GA4 Property",
            description=(
                "GA4 numeric property ID. Choose an accessible property or paste "
                "a property ID; the numeric ID is under GA4 Admin > Property "
                "Settings."
            ),
            placeholder="Select or paste a GA4 property ID",
        )
    }


def _filter_item_schema(dimension: bool) -> dict[str, Any]:
    filter_types = DIMENSION_FILTER_TYPES if dimension else METRIC_FILTER_TYPES
    props: dict[str, Any] = {
        "field": {"type": "string", "title": "Field"},
        "filter_type": {"type": "string", "enum": list(filter_types)},
        "match_type": {"type": "string", "enum": list(STRING_MATCH_TYPES)},
        "operation": {"type": "string", "enum": list(NUMERIC_OPERATIONS)},
        "value": {"type": "string"},
        "from_value": {"type": "string"},
        "to_value": {"type": "string"},
        "case_sensitive": {"type": "boolean"},
        "value_type": {"type": "string", "enum": ["double", "integer"]},
        "negate": {"type": "boolean"},
    }
    return {
        "type": "object",
        "properties": props,
    }


def _order_item_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "properties": {
            "field_type": {"type": "string", "enum": ["metric", "dimension"]},
            "field": {"type": "string"},
            "desc": {"type": "boolean"},
            "order_type": {"type": "string", "enum": list(DIMENSION_ORDER_TYPES)},
        },
    }


def ga4_report_field_schemas() -> dict[str, Any]:
    return {
        "date_range": _mirror_field(
            title="Date range",
            description="GA4 reporting period. Choose Custom to enter dates or relative GA4 values.",
            default=DEFAULT_DATE_RANGE,
            enum=list(DATE_RANGE_PRESETS),
        ),
        "start_date": _mirror_field(
            title="Start date",
            description="Start date for a custom range: YYYY-MM-DD or a GA4 relative value such as 30daysAgo.",
            placeholder="YYYY-MM-DD or 30daysAgo",
        ),
        "end_date": _mirror_field(
            title="End date",
            description="End date for a custom range: YYYY-MM-DD or a GA4 relative value such as today.",
            placeholder="YYYY-MM-DD or today",
        ),
        "metrics": _mirror_field(
            title="Metrics",
            description="GA4 metric API names (for example activeUsers, sessions, screenPageViews).",
            field_type="array",
            default=list(DEFAULT_METRICS),
            items={"type": "string"},
            placeholder="Search or add GA4 metrics",
        ),
        "dimensions": _mirror_field(
            title="Dimensions",
            description="Optional GA4 dimension API names (for example date, country, sessionSource).",
            field_type="array",
            default=[],
            items={"type": "string"},
            placeholder="Search or add GA4 dimensions",
        ),
        "limit": _mirror_field(
            title="Limit",
            description="Maximum rows per API request (also the page size when Fetch all rows is enabled).",
            field_type="integer",
            default=DEFAULT_LIMIT,
            minimum=1,
            maximum=MAX_LIMIT,
        ),
        "offset": _mirror_field(
            title="Offset",
            description="Zero-based row offset for manual pagination.",
            field_type="integer",
            default=0,
            minimum=0,
        ),
        "return_all": _mirror_field(
            title="Fetch all rows",
            description=(
                "Automatically repeat the report with limit/offset until GA4 "
                f"rowCount is reached (maximum {MAX_AUTO_PAGES} pages)."
            ),
            field_type="boolean",
            default=False,
        ),
        "keep_empty_rows": _mirror_field(
            title="Keep empty rows",
            description="Include dimension rows whose metrics are all zero.",
            field_type="boolean",
            default=False,
        ),
        "metric_aggregations": _mirror_field(
            title="Metric aggregations",
            description="Optional report-level aggregations: TOTAL, MINIMUM, MAXIMUM.",
            field_type="array",
            default=[],
            items={"type": "string", "enum": list(METRIC_AGGREGATIONS)},
        ),
        "dimension_filter_logic": _mirror_field(
            title="Dimension filter logic",
            description="Combine multiple dimension filters with AND or OR.",
            default="and",
            enum=["and", "or"],
        ),
        "dimension_filters": _mirror_field(
            title="Dimension filters",
            description="Guided dimension filters converted to GA4 dimensionFilter expressions.",
            field_type="array",
            default=[],
            items=_filter_item_schema(dimension=True),
        ),
        "metric_filter_logic": _mirror_field(
            title="Metric filter logic",
            description="Combine multiple metric filters with AND or OR.",
            default="and",
            enum=["and", "or"],
        ),
        "metric_filters": _mirror_field(
            title="Metric filters",
            description="Guided metric filters converted to GA4 metricFilter expressions.",
            field_type="array",
            default=[],
            items=_filter_item_schema(dimension=False),
        ),
        "order_by": _mirror_field(
            title="Order by",
            description="Sort rows by metrics or dimensions; converted to GA4 orderBys.",
            field_type="array",
            default=[],
            items=_order_item_schema(),
        ),
        "currency_code": _mirror_field(
            title="Currency code",
            description="Optional ISO 4217 currency code for currency metrics (for example USD).",
            placeholder="USD",
        ),
        "return_property_quota": _mirror_field(
            title="Return property quota",
            description="Include the property's current quota state in the response.",
            field_type="boolean",
            default=False,
        ),
    }


def ga4_realtime_field_schemas() -> dict[str, Any]:
    all_fields = ga4_report_field_schemas()
    keep = (
        "metrics",
        "dimensions",
        "limit",
        "offset",
        "return_all",
        "metric_aggregations",
        "dimension_filter_logic",
        "dimension_filters",
        "metric_filter_logic",
        "metric_filters",
        "order_by",
        "return_property_quota",
    )
    return {name: all_fields[name] for name in keep}


@dataclass(frozen=True)
class Ga4RequestPlan:
    """Prepared GA4 request body plus pagination intent."""

    body: dict[str, Any]
    return_all: bool = False


def _as_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    return bool(value)


def _require_int(value: Any, name: str, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{name} must be an integer.")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be an integer.") from exc
    if minimum is not None and parsed < minimum:
        raise ValueError(f"{name} must be at least {minimum}.")
    if maximum is not None and parsed > maximum:
        raise ValueError(f"{name} must be at most {maximum}.")
    return parsed


def _normalize_ga4_field_list(value: Any, label: str) -> list[dict[str, Any]]:
    if isinstance(value, str):
        raw_items: list[Any] = [part.strip() for part in value.split(",")]
    elif isinstance(value, list):
        raw_items = value
    else:
        raise ValueError(f"{label} must be a list of GA4 API names or objects.")
    out: list[dict[str, Any]] = []
    for item in raw_items:
        if isinstance(item, str):
            name = item.strip()
            if name:
                out.append({"name": name})
        elif isinstance(item, dict):
            copied = dict(item)
            if not any(str(copied.get(key) or "").strip() for key in ("name", "expression")):
                raise ValueError(f"Each {label} object requires a name or expression.")
            out.append(copied)
        elif item is not None:
            raise ValueError(f"{label} entries must be strings or objects.")
    return out


def _complete_week_range(now: date) -> tuple[str, str]:
    start_of_week = now - timedelta(days=now.weekday())
    start = start_of_week - timedelta(days=7)
    end = start + timedelta(days=6)
    return start.isoformat(), end.isoformat()


def _complete_month_range(now: date) -> tuple[str, str]:
    first_of_month = now.replace(day=1)
    end = first_of_month - timedelta(days=1)
    start = end.replace(day=1)
    return start.isoformat(), end.isoformat()


def _date_range_for(params: dict[str, Any]) -> list[dict[str, str]]:
    raw_range = params.get("date_range")
    if raw_range in (None, "") and (
        str(params.get("start_date") or "").strip()
        or str(params.get("end_date") or "").strip()
    ):
        selected = "custom"
    else:
        selected = str(raw_range or DEFAULT_DATE_RANGE).strip()
    if selected not in DATE_RANGE_PRESETS:
        raise ValueError(
            f"Unsupported date_range '{selected}'. Use one of: "
            + ", ".join(DATE_RANGE_PRESETS)
        )
    today_utc = datetime.now(timezone.utc).date()
    relative = {
        "last_7_days": ("7daysAgo", "today"),
        "last_14_days": ("14daysAgo", "today"),
        "last_28_days": ("28daysAgo", "today"),
        "last_30_days": ("30daysAgo", "today"),
        "last_90_days": ("90daysAgo", "today"),
        "today": ("today", "today"),
        "yesterday": ("yesterday", "yesterday"),
    }
    if selected in relative:
        start, end = relative[selected]
        return [{"startDate": start, "endDate": end}]
    if selected == "last_complete_week":
        start, end = _complete_week_range(today_utc)
        return [{"startDate": start, "endDate": end}]
    if selected == "last_complete_month":
        start, end = _complete_month_range(today_utc)
        return [{"startDate": start, "endDate": end}]

    # Custom range: either explicit ISO dates or GA4 relative expressions.
    start = str(params.get("start_date") or "").strip()
    end = str(params.get("end_date") or "").strip()
    if not start or not end:
        raise ValueError("Custom date_range requires both start_date and end_date.")
    try:
        start_day = date.fromisoformat(start)
        end_day = date.fromisoformat(end)
    except ValueError:
        start_day = end_day = None
    if start_day and end_day and start_day > end_day:
        raise ValueError("start_date cannot be after end_date.")
    return [{"startDate": start, "endDate": end}]


def _normalize_aggregations(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = [part.strip() for part in value.split(",")]
    elif isinstance(value, list):
        raw = [str(item).strip() for item in value]
    else:
        raise ValueError("metric_aggregations must be a list.")
    out: list[str] = []
    for item in raw:
        if not item:
            continue
        upper = item.upper()
        if upper not in METRIC_AGGREGATIONS:
            raise ValueError(
                f"Unsupported metric aggregation '{item}'. Use TOTAL, MINIMUM, or MAXIMUM."
            )
        if upper not in out:
            out.append(upper)
    return out


def _numeric_filter_value(raw_value: Any, value_type: str, label: str) -> Any:
    if raw_value is None or str(raw_value).strip() == "":
        raise ValueError(f"{label} requires a numeric value.")
    integer = value_type.lower() in {"integer", "int", "int64", "int64value"}
    if integer:
        try:
            return {"int64Value": int(str(raw_value))}
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{label} value must be an integer.") from exc
    try:
        return {"doubleValue": float(str(raw_value))}
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} value must be a number.") from exc


def _build_dimension_filter(params: dict[str, Any]) -> dict[str, Any] | None:
    rows = params.get("dimension_filters")
    if rows in (None, ""):
        return None
    if not isinstance(rows, list):
        raise ValueError("dimension_filters must be a list of filter objects.")
    expressions: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"dimension_filters[{idx}] must be an object.")
        field_name = str(row.get("field") or "").strip()
        if not field_name:
            raise ValueError(f"dimension_filters[{idx}] requires a dimension field.")
        filter_type = str(row.get("filter_type") or "string").strip().lower()
        if filter_type not in DIMENSION_FILTER_TYPES:
            raise ValueError(
                f"dimension_filters[{idx}].filter_type must be string, in_list, or numeric."
            )
        if filter_type == "string":
            match_type = str(row.get("match_type") or "EXACT").strip().upper()
            if match_type not in STRING_MATCH_TYPES:
                raise ValueError(
                    f"dimension_filters[{idx}].match_type '{match_type}' is not supported."
                )
            raw_value = row.get("value")
            if raw_value is None or str(raw_value) == "":
                raise ValueError(f"dimension_filters[{idx}] requires a value.")
            expression: dict[str, Any] = {
                "filter": {
                    "fieldName": field_name,
                    "stringFilter": {
                        "matchType": match_type,
                        "value": str(raw_value),
                        "caseSensitive": _as_bool(row.get("case_sensitive", False)),
                    },
                }
            }
        elif filter_type == "in_list":
            raw_values = row.get("value")
            if isinstance(raw_values, list):
                values = [str(v).strip() for v in raw_values if str(v).strip()]
            else:
                values = [
                    part.strip()
                    for part in str(raw_values or "").split(",")
                    if part.strip()
                ]
            if not values:
                raise ValueError(f"dimension_filters[{idx}] requires at least one list value.")
            expression = {
                "filter": {
                    "fieldName": field_name,
                    "inListFilter": {
                        "values": values,
                        "caseSensitive": _as_bool(row.get("case_sensitive", False)),
                    },
                }
            }
        else:
            operation = str(row.get("operation") or "EQUAL").strip().upper()
            if operation not in NUMERIC_OPERATIONS:
                raise ValueError(
                    f"dimension_filters[{idx}].operation '{operation}' is not supported."
                )
            expression = {
                "filter": {
                    "fieldName": field_name,
                    "numericFilter": {
                        "operation": operation,
                        "value": _numeric_filter_value(
                            row.get("value"),
                            str(row.get("value_type") or "double"),
                            f"dimension_filters[{idx}]",
                        ),
                    },
                }
            }
        if _as_bool(row.get("negate", False)):
            expression = {"notExpression": expression}
        expressions.append(expression)
    if not expressions:
        return None
    if len(expressions) == 1:
        return expressions[0]
    logic = str(params.get("dimension_filter_logic") or "and").strip().lower()
    if logic not in ("and", "or"):
        raise ValueError("dimension_filter_logic must be 'and' or 'or'.")
    group = "andGroup" if logic == "and" else "orGroup"
    return {group: {"expressions": expressions}}


def _build_metric_filter(params: dict[str, Any]) -> dict[str, Any] | None:
    rows = params.get("metric_filters")
    if rows in (None, ""):
        return None
    if not isinstance(rows, list):
        raise ValueError("metric_filters must be a list of filter objects.")
    expressions: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"metric_filters[{idx}] must be an object.")
        field_name = str(row.get("field") or "").strip()
        if not field_name:
            raise ValueError(f"metric_filters[{idx}] requires a metric field.")
        filter_type = str(row.get("filter_type") or "numeric").strip().lower()
        if filter_type not in METRIC_FILTER_TYPES:
            raise ValueError(f"metric_filters[{idx}].filter_type must be numeric or between.")
        value_type = str(row.get("value_type") or "double")
        if filter_type == "numeric":
            operation = str(row.get("operation") or "GREATER_THAN").strip().upper()
            if operation not in NUMERIC_OPERATIONS:
                raise ValueError(
                    f"metric_filters[{idx}].operation '{operation}' is not supported."
                )
            expression = {
                "filter": {
                    "fieldName": field_name,
                    "numericFilter": {
                        "operation": operation,
                        "value": _numeric_filter_value(
                            row.get("value"), value_type, f"metric_filters[{idx}]"
                        ),
                    },
                }
            }
        else:
            expression = {
                "filter": {
                    "fieldName": field_name,
                    "betweenFilter": {
                        "fromValue": _numeric_filter_value(
                            row.get("from_value"), value_type, f"metric_filters[{idx}].from_value"
                        ),
                        "toValue": _numeric_filter_value(
                            row.get("to_value"), value_type, f"metric_filters[{idx}].to_value"
                        ),
                    },
                }
            }
        if _as_bool(row.get("negate", False)):
            expression = {"notExpression": expression}
        expressions.append(expression)
    if not expressions:
        return None
    if len(expressions) == 1:
        return expressions[0]
    logic = str(params.get("metric_filter_logic") or "and").strip().lower()
    if logic not in ("and", "or"):
        raise ValueError("metric_filter_logic must be 'and' or 'or'.")
    group = "andGroup" if logic == "and" else "orGroup"
    return {group: {"expressions": expressions}}


def _build_order_bys(params: dict[str, Any]) -> list[dict[str, Any]]:
    rows = params.get("order_by")
    if rows in (None, ""):
        return []
    if not isinstance(rows, list):
        raise ValueError("order_by must be a list of order objects.")
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        if not isinstance(row, dict):
            raise ValueError(f"order_by[{idx}] must be an object.")
        field_type = str(row.get("field_type") or "metric").strip().lower()
        field_name = str(row.get("field") or "").strip()
        if not field_name:
            raise ValueError(f"order_by[{idx}] requires a field.")
        desc = _as_bool(row.get("desc", False))
        if field_type == "metric":
            out.append({"desc": desc, "metric": {"metricName": field_name}})
        elif field_type == "dimension":
            dimension: dict[str, Any] = {"dimensionName": field_name}
            order_type = str(row.get("order_type") or "").strip().upper()
            if order_type:
                if order_type not in DIMENSION_ORDER_TYPES:
                    raise ValueError(
                        f"order_by[{idx}].order_type '{order_type}' is not supported."
                    )
                dimension["orderType"] = order_type
            out.append({"desc": desc, "dimension": dimension})
        else:
            raise ValueError(f"order_by[{idx}].field_type must be metric or dimension.")
    return out


def build_ga4_request(
    operation: str,
    params: dict[str, Any] | None,
    raw_body: dict[str, Any] | None = None,
) -> Ga4RequestPlan:
    """Translate guided GA4 fields into a Data API v1beta request body.

    If the caller supplied a raw request body and no guided fields, the raw
    body is preserved byte-for-byte (as a dict) for backwards compatibility.
    Guided fields are merged first and the raw body is then applied over them,
    so explicit raw JSON always wins.
    """
    if operation not in GA4_REPORT_OPERATIONS:
        raise ValueError(f"Unsupported GA4 report operation '{operation}'.")
    values = dict(params or {})
    structured_names = GA4_REALTIME_FIELDS if operation == "run_realtime_report" else GA4_REPORT_FIELDS
    has_structured = any(name in values for name in structured_names)
    raw = dict(raw_body) if isinstance(raw_body, dict) else None
    if raw is not None and not has_structured:
        return Ga4RequestPlan(body=raw, return_all=False)

    body: dict[str, Any] = {}
    is_realtime = operation == "run_realtime_report"

    if not is_realtime:
        if "date_range" in values or "start_date" in values or "end_date" in values:
            body["dateRanges"] = _date_range_for(values)
        elif raw is None or "dateRanges" not in raw:
            body["dateRanges"] = _date_range_for({"date_range": DEFAULT_DATE_RANGE})

    metrics_present = "metrics" in values
    if metrics_present:
        metrics = _normalize_ga4_field_list(values.get("metrics"), "metrics")
        if not metrics:
            raise ValueError(f"{operation} requires at least one metric.")
        body["metrics"] = metrics
    elif not (raw and "metrics" in raw):
        body["metrics"] = [{"name": name} for name in DEFAULT_METRICS]

    if "dimensions" in values:
        dimensions = _normalize_ga4_field_list(values.get("dimensions"), "dimensions")
        if dimensions:
            body["dimensions"] = dimensions

    if "limit" in values:
        body["limit"] = _require_int(
            values.get("limit"), "limit", minimum=1, maximum=MAX_LIMIT
        )
    elif not (raw and "limit" in raw):
        body["limit"] = DEFAULT_LIMIT

    if "offset" in values:
        offset = _require_int(values.get("offset"), "offset", minimum=0)
        if offset or not (raw and "offset" in raw):
            body["offset"] = offset

    if not is_realtime:
        if "keep_empty_rows" in values:
            body["keepEmptyRows"] = _as_bool(values.get("keep_empty_rows"))
        if "currency_code" in values and str(values.get("currency_code") or "").strip():
            body["currencyCode"] = str(values.get("currency_code")).strip().upper()

    if "metric_aggregations" in values:
        aggregations = _normalize_aggregations(values.get("metric_aggregations"))
        if aggregations:
            body["metricAggregations"] = aggregations

    dimension_filter = _build_dimension_filter(values)
    if dimension_filter is not None:
        body["dimensionFilter"] = dimension_filter
    metric_filter = _build_metric_filter(values)
    if metric_filter is not None:
        body["metricFilter"] = metric_filter

    order_bys = _build_order_bys(values)
    if order_bys:
        body["orderBys"] = order_bys

    if "return_property_quota" in values:
        body["returnPropertyQuota"] = _as_bool(values.get("return_property_quota"))

    if raw:
        body.update(raw)

    return Ga4RequestPlan(body=body, return_all=_as_bool(values.get("return_all", False)))


__all__ = [
    "DATE_RANGE_PRESETS",
    "DEFAULT_LIMIT",
    "DEFAULT_METRICS",
    "DIMENSION_FILTER_TYPES",
    "DIMENSION_ORDER_TYPES",
    "Ga4RequestPlan",
    "GA4_REALTIME_FIELDS",
    "GA4_REPORT_FIELDS",
    "GA4_REPORT_OPERATIONS",
    "GA4_STRUCTURED_FIELDS",
    "MAX_AUTO_PAGES",
    "MAX_LIMIT",
    "METRIC_AGGREGATIONS",
    "METRIC_FILTER_TYPES",
    "NUMERIC_OPERATIONS",
    "STRING_MATCH_TYPES",
    "build_ga4_request",
    "ga4_property_field",
    "ga4_realtime_field_schemas",
    "ga4_report_field_schemas",
]
