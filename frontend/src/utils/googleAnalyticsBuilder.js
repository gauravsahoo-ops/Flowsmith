/**
 * Shared constants for the Google Analytics 4 guided report builder.
 *
 * These values mirror backend/app/connectors/google_analytics.py so the node
 * form, tests, and request conversion all describe the same GA4 fields.
 */

export const GA4_REPORT_OPERATIONS = Object.freeze(['run_report', 'run_realtime_report'])

export const GA4_BUILDER_FIELD_NAMES = Object.freeze([
  'date_range',
  'start_date',
  'end_date',
  'metrics',
  'dimensions',
  'limit',
  'offset',
  'return_all',
  'keep_empty_rows',
  'metric_aggregations',
  'dimension_filter_logic',
  'dimension_filters',
  'metric_filter_logic',
  'metric_filters',
  'order_by',
  'currency_code',
  'return_property_quota',
])

export const GA4_BUILDER_FIELD_SET = new Set(GA4_BUILDER_FIELD_NAMES)

export const GA4_DEFAULTS = Object.freeze({
  date_range: 'last_7_days',
  metrics: ['activeUsers'],
  dimensions: [],
  limit: 10000,
  offset: 0,
  return_all: false,
  keep_empty_rows: false,
  metric_aggregations: [],
  dimension_filter_logic: 'and',
  dimension_filters: [],
  metric_filter_logic: 'and',
  metric_filters: [],
  order_by: [],
  return_property_quota: false,
})

export const GA4_DATE_RANGE_OPTIONS = Object.freeze([
  { value: 'last_7_days', label: 'Last 7 days' },
  { value: 'last_14_days', label: 'Last 14 days' },
  { value: 'last_28_days', label: 'Last 28 days' },
  { value: 'last_30_days', label: 'Last 30 days' },
  { value: 'last_90_days', label: 'Last 90 days' },
  { value: 'today', label: 'Today' },
  { value: 'yesterday', label: 'Yesterday' },
  { value: 'last_complete_week', label: 'Last complete calendar week' },
  { value: 'last_complete_month', label: 'Last complete calendar month' },
  { value: 'custom', label: 'Custom' },
])

export const GA4_DIMENSION_FILTER_TYPES = Object.freeze([
  { value: 'string', label: 'String match' },
  { value: 'in_list', label: 'In list' },
  { value: 'numeric', label: 'Numeric' },
])

export const GA4_METRIC_FILTER_TYPES = Object.freeze([
  { value: 'numeric', label: 'Numeric comparison' },
  { value: 'between', label: 'Between' },
])

export const GA4_STRING_MATCH_TYPES = Object.freeze([
  { value: 'EXACT', label: 'Exactly matches' },
  { value: 'CONTAINS', label: 'Contains' },
  { value: 'BEGINS_WITH', label: 'Begins with' },
  { value: 'ENDS_WITH', label: 'Ends with' },
  { value: 'FULL_REGEXP', label: 'Full regexp match' },
  { value: 'PARTIAL_REGEXP', label: 'Partial regexp match' },
])

export const GA4_NUMERIC_OPERATIONS = Object.freeze([
  { value: 'EQUAL', label: 'Equals' },
  { value: 'GREATER_THAN', label: 'Greater than' },
  { value: 'GREATER_THAN_OR_EQUAL', label: 'Greater than or equal' },
  { value: 'LESS_THAN', label: 'Less than' },
  { value: 'LESS_THAN_OR_EQUAL', label: 'Less than or equal' },
])

export const GA4_METRIC_AGGREGATIONS = Object.freeze([
  { value: 'TOTAL', label: 'Total' },
  { value: 'MINIMUM', label: 'Minimum' },
  { value: 'MAXIMUM', label: 'Maximum' },
])

export const GA4_DIMENSION_ORDER_TYPES = Object.freeze([
  { value: 'ALPHANUMERIC', label: 'Alphanumeric' },
  { value: 'CASE_INSENSITIVE_ALPHANUMERIC', label: 'Case-insensitive alphanumeric' },
  { value: 'NUMERIC', label: 'Numeric' },
])

export function emptyDimensionFilter() {
  return {
    field: '',
    filter_type: 'string',
    match_type: 'EXACT',
    value: '',
    case_sensitive: false,
    negate: false,
  }
}

export function emptyMetricFilter() {
  return {
    field: '',
    filter_type: 'numeric',
    operation: 'GREATER_THAN',
    value: '',
    from_value: '',
    to_value: '',
    value_type: 'double',
    negate: false,
  }
}

export function emptyOrderBy() {
  return {
    field_type: 'metric',
    field: '',
    desc: true,
    order_type: 'ALPHANUMERIC',
  }
}

export function normalizeGA4List(value, fallback = []) {
  if (Array.isArray(value)) return value
  if (typeof value === 'string') {
    return value
      .split(/[\n,]/)
      .map((item) => item.trim())
      .filter(Boolean)
  }
  if (value === undefined || value === null) return [...fallback]
  return [value]
}
