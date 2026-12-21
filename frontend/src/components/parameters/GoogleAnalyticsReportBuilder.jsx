import React from 'react'
import MultiValueSelect from './MultiValueSelect'
import SearchableSelect from '../SearchableSelect'
import {
  GA4_DATE_RANGE_OPTIONS,
  GA4_DEFAULTS,
  GA4_DIMENSION_FILTER_TYPES,
  GA4_DIMENSION_ORDER_TYPES,
  GA4_METRIC_AGGREGATIONS,
  GA4_METRIC_FILTER_TYPES,
  GA4_NUMERIC_OPERATIONS,
  GA4_STRING_MATCH_TYPES,
  emptyDimensionFilter,
  emptyMetricFilter,
  emptyOrderBy,
  normalizeGA4List,
} from '../../utils/googleAnalyticsBuilder'
import './GoogleAnalyticsReportBuilder.css'

function fieldValue(row, key, fallback) {
  return row?.[key] !== undefined && row?.[key] !== null ? row[key] : fallback
}

function isIsoDate(value) {
  return /^\d{4}-\d{2}-\d{2}$/.test(String(value || '').trim())
}

function Toggle({ checked, onChange, label, hint, testId }) {
  return (
    <label className="ga4-toggle" data-testid={testId}>
      <input
        type="checkbox"
        checked={Boolean(checked)}
        onChange={(event) => onChange(event.target.checked)}
      />
      <span>
        <span className="ga4-toggle-label">{label}</span>
        {hint && <span className="ga4-toggle-hint">{hint}</span>}
      </span>
    </label>
  )
}

function RuleField({ label, children, className = '' }) {
  return (
    <label className={`ga4-rule-control ${className}`.trim()}>
      <span className="ga4-control-label">{label}</span>
      {children}
    </label>
  )
}

/**
 * Guided GA4 report builder.
 *
 * Renders the friendly fields declared by the backend Google Analytics
 * operation schema and exposes live metric/dimension options discovered from
 * the connected property's metadata. The backend converts these fields into
 * official GA4 Data API v1beta request bodies.
 */
export default function GoogleAnalyticsReportBuilder({
  operation = 'run_report',
  params = {},
  onChange,
  propertyId = '',
  metricOptions = [],
  dimensionOptions = [],
  metricsLoading = false,
  dimensionsLoading = false,
  metricsError = '',
  dimensionsError = '',
  errors = {},
}) {
  const isRealtime = operation === 'run_realtime_report'
  const safeParams = params || {}
  const update = (patch) => onChange?.({ ...safeParams, ...patch })

  const dateRange = fieldValue(safeParams, 'date_range', GA4_DEFAULTS.date_range)
  const startDate = fieldValue(safeParams, 'start_date', '')
  const endDate = fieldValue(safeParams, 'end_date', '')
  const metrics = normalizeGA4List(safeParams.metrics, GA4_DEFAULTS.metrics)
  const dimensions = normalizeGA4List(safeParams.dimensions, GA4_DEFAULTS.dimensions)
  const limit = fieldValue(safeParams, 'limit', GA4_DEFAULTS.limit)
  const offset = fieldValue(safeParams, 'offset', GA4_DEFAULTS.offset)
  const returnAll = Boolean(fieldValue(safeParams, 'return_all', false))
  const keepEmptyRows = Boolean(fieldValue(safeParams, 'keep_empty_rows', false))
  const metricAggregations = normalizeGA4List(
    safeParams.metric_aggregations,
    [],
  ).map((item) => String(item).toUpperCase())
  const returnPropertyQuota = Boolean(
    fieldValue(safeParams, 'return_property_quota', false),
  )
  const currencyCode = fieldValue(safeParams, 'currency_code', '')
  const dimensionFilters = Array.isArray(safeParams.dimension_filters)
    ? safeParams.dimension_filters
    : []
  const metricFilters = Array.isArray(safeParams.metric_filters)
    ? safeParams.metric_filters
    : []
  const orderBy = Array.isArray(safeParams.order_by) ? safeParams.order_by : []
  const dimensionFilterLogic = fieldValue(
    safeParams,
    'dimension_filter_logic',
    'and',
  )
  const metricFilterLogic = fieldValue(safeParams, 'metric_filter_logic', 'and')

  const updateDimensionFilter = (index, patch) => {
    update({
      dimension_filters: dimensionFilters.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    })
  }

  const updateMetricFilter = (index, patch) => {
    update({
      metric_filters: metricFilters.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    })
  }

  const updateOrderBy = (index, patch) => {
    update({
      order_by: orderBy.map((row, rowIndex) =>
        rowIndex === index ? { ...row, ...patch } : row,
      ),
    })
  }

  const toggleAggregation = (value) => {
    const next = metricAggregations.includes(value)
      ? metricAggregations.filter((item) => item !== value)
      : [...metricAggregations, value]
    update({ metric_aggregations: next })
  }

  const metricsEmpty = metrics.length === 0
  const customDateError = !isRealtime && dateRange === 'custom'
    ? (!startDate || !endDate
        ? 'Custom range needs both a start date and an end date.'
        : isIsoDate(startDate) && isIsoDate(endDate) && startDate > endDate
          ? 'Start date cannot be after end date.'
          : '')
    : ''

  return (
    <div className="ga4-builder" data-testid="ga4-report-builder">
      <div className="ga4-builder-head">
        <div>
          <h4>GA4 report builder</h4>
          <p className="dncp-field-hint">
            Guided fields are converted to GA4 Data API v1beta requests. Picked
            metrics and dimensions come live from the selected property&apos;s
            metadata.
          </p>
        </div>
        <span className="ga4-builder-badge">
          {isRealtime ? 'Realtime report' : 'Standard report'}
        </span>
      </div>

      {!isRealtime && (
        <section
          className="ga4-builder-section"
          data-testid="ga4-date-range-section"
        >
          <div className="ga4-section-title">Date range</div>
          <div className="ga4-date-grid">
            <label className="ga4-rule-control">
              <span className="ga4-control-label">Period</span>
              <select
                className="dncp-input"
                value={dateRange}
                onChange={(event) => update({ date_range: event.target.value })}
                aria-label="GA4 date range"
                data-testid="ga4-date-range-select"
              >
                {GA4_DATE_RANGE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
            </label>
            {dateRange === 'custom' && (
              <>
                <label className="ga4-rule-control">
                  <span className="ga4-control-label">Start date</span>
                  <input
                    className="dncp-input"
                    value={startDate}
                    onChange={(event) =>
                      update({ start_date: event.target.value })
                    }
                    placeholder="YYYY-MM-DD or 30daysAgo"
                    aria-label="Custom start date"
                    data-testid="ga4-start-date"
                  />
                  {errors.start_date && (
                    <span className="dncp-field-error">{errors.start_date}</span>
                  )}
                </label>
                <label className="ga4-rule-control">
                  <span className="ga4-control-label">End date</span>
                  <input
                    className="dncp-input"
                    value={endDate}
                    onChange={(event) =>
                      update({ end_date: event.target.value })
                    }
                    placeholder="YYYY-MM-DD or today"
                    aria-label="Custom end date"
                    data-testid="ga4-end-date"
                  />
                  {errors.end_date && (
                    <span className="dncp-field-error">{errors.end_date}</span>
                  )}
                </label>
              </>
            )}
          </div>
          {dateRange === 'custom' && (
            <span className="dncp-field-hint">
              Use ISO dates (YYYY-MM-DD) or GA4 relative values such as
              30daysAgo / today. The start date cannot be after the end date.
            </span>
          )}
          {customDateError && (
            <span
              className="dncp-field-error"
              role="alert"
              data-testid="ga4-custom-date-error"
            >
              {customDateError}
            </span>
          )}
        </section>
      )}

      <section
        className="ga4-builder-section"
        data-testid="ga4-metrics-section"
      >
        <div className="ga4-section-title">
          Metrics <span className="ga4-required">*</span>
        </div>
        <MultiValueSelect
          values={metrics}
          onChange={(next) => update({ metrics: next })}
          options={metricOptions}
          placeholder="Search or add GA4 metrics"
          searchPlaceholder="Search live GA4 metrics by name or API name."
          emptyMessage="No metrics match. Type a metric API name to add it."
          allowCustom
          customLabel="Use metric API name"
          loading={metricsLoading}
        />
        <div className="ga4-option-status">
          {!propertyId && (
            <span>Select a GA4 property to load live metrics from metadata.</span>
          )}
          {propertyId && metricsLoading && <span>Loading metrics from GA4 metadata...</span>}
          {propertyId && metricsError && (
            <span className="ga4-option-error">
              Live metrics unavailable: {metricsError} You can still add metric API names.
            </span>
          )}
          {propertyId && !metricsLoading && !metricsError && metricOptions.length > 0 && (
            <span>{metricOptions.length} metrics loaded from GA4 metadata.</span>
          )}
        </div>
        {metricsEmpty && (
          <span className="dncp-field-error" role="alert" data-testid="ga4-metrics-error">
            Add at least one metric (or provide a raw request body in Advanced
            Options).
          </span>
        )}
      </section>

      <section
        className="ga4-builder-section"
        data-testid="ga4-dimensions-section"
      >
        <div className="ga4-section-title">Dimensions</div>
        <MultiValueSelect
          values={dimensions}
          onChange={(next) => update({ dimensions: next })}
          options={dimensionOptions}
          placeholder="Search or add GA4 dimensions"
          searchPlaceholder="Search live GA4 dimensions by name or API name."
          emptyMessage="No dimensions match. Type a dimension API name to add it."
          allowCustom
          customLabel="Use dimension API name"
          loading={dimensionsLoading}
        />
        <div className="ga4-option-status">
          {!propertyId && (
            <span>Select a GA4 property to load live dimensions from metadata.</span>
          )}
          {propertyId && dimensionsLoading && (
            <span>Loading dimensions from GA4 metadata...</span>
          )}
          {propertyId && dimensionsError && (
            <span className="ga4-option-error">
              Live dimensions unavailable: {dimensionsError} You can still add dimension API names.
            </span>
          )}
          {propertyId && !dimensionsLoading && !dimensionsError && dimensionOptions.length > 0 && (
            <span>{dimensionOptions.length} dimensions loaded from GA4 metadata.</span>
          )}
        </div>
      </section>

      <section
        className="ga4-builder-section"
        data-testid="ga4-options-section"
      >
        <div className="ga4-section-title">Result options</div>
        <div className="ga4-number-grid">
          <label className="ga4-rule-control">
            <span className="ga4-control-label">
              {returnAll ? 'Page size (limit)' : 'Limit'}
            </span>
            <input
              type="number"
              min="1"
              max="250000"
              className="dncp-input"
              value={limit}
              onChange={(event) => {
                const raw = event.target.value
                update({ limit: raw === '' ? undefined : Number(raw) })
              }}
              aria-label="GA4 row limit"
              data-testid="ga4-limit-input"
            />
          </label>
          {!returnAll && (
            <label className="ga4-rule-control">
              <span className="ga4-control-label">Offset</span>
              <input
                type="number"
                min="0"
                className="dncp-input"
                value={offset}
                onChange={(event) => {
                  const raw = event.target.value
                  update({ offset: raw === '' ? undefined : Number(raw) })
                }}
                aria-label="GA4 row offset"
                data-testid="ga4-offset-input"
              />
            </label>
          )}
        </div>
        <Toggle
          checked={returnAll}
          onChange={(checked) =>
            update({ return_all: checked, ...(checked ? { offset: 0 } : {}) })
          }
          label="Fetch all rows (auto-paginate)"
          hint="Repeats the report with JSON body limit/offset until GA4 rowCount is reached. Capped at 100 pages."
          testId="ga4-return-all-toggle"
        />
        {!isRealtime && (
          <Toggle
            checked={keepEmptyRows}
            onChange={(checked) => update({ keep_empty_rows: checked })}
            label="Keep empty rows"
            hint="Include dimension rows whose metrics are all zero."
            testId="ga4-keep-empty-toggle"
          />
        )}
      </section>

      <section
        className="ga4-builder-section"
        data-testid="ga4-dimension-filters-section"
      >
        <div className="ga4-section-header">
          <div className="ga4-section-title">Dimension filters</div>
          {dimensionFilters.length > 1 && (
            <label className="ga4-inline-select">
              <span>Combine with</span>
              <select
                className="dncp-input"
                value={dimensionFilterLogic}
                onChange={(event) =>
                  update({ dimension_filter_logic: event.target.value })
                }
                aria-label="Dimension filter logic"
              >
                <option value="and">AND</option>
                <option value="or">OR</option>
              </select>
            </label>
          )}
        </div>
        {dimensionFilters.length === 0 && (
          <p className="dncp-field-hint">
            No dimension filters. Add one to restrict rows by a dimension value.
          </p>
        )}
        {dimensionFilters.map((row, index) => {
          const filterType = row.filter_type || 'string'
          const isString = filterType === 'string'
          const isList = filterType === 'in_list'
          const isNumeric = filterType === 'numeric'
          return (
            <div
              className="ga4-rule-card"
              key={index}
              data-testid={`ga4-dimension-filter-${index}`}
            >
              <div className="ga4-rule-grid">
                <RuleField label="Dimension">
                  <SearchableSelect
                    value={row.field || ''}
                    onChange={(next) => updateDimensionFilter(index, { field: next })}
                    options={dimensionOptions}
                    placeholder="Search dimensions"
                    searchPlaceholder="Search GA4 dimensions."
                    emptyMessage="No dimensions match. Type an API name."
                    allowCustom
                    customLabel="Use dimension API name"
                    loading={dimensionsLoading}
                    maxDropdownHeight={220}
                  />
                </RuleField>
                <RuleField label="Filter type">
                  <select
                    className="dncp-input"
                    value={filterType}
                    onChange={(event) =>
                      updateDimensionFilter(index, {
                        filter_type: event.target.value,
                      })
                    }
                    aria-label={`Dimension filter ${index + 1} type`}
                  >
                    {GA4_DIMENSION_FILTER_TYPES.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </RuleField>
                {isString && (
                  <RuleField label="Match type">
                    <select
                      className="dncp-input"
                      value={row.match_type || 'EXACT'}
                      onChange={(event) =>
                        updateDimensionFilter(index, {
                          match_type: event.target.value,
                        })
                      }
                      aria-label={`Dimension filter ${index + 1} match type`}
                    >
                      {GA4_STRING_MATCH_TYPES.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </RuleField>
                )}
                {isNumeric && (
                  <RuleField label="Operation">
                    <select
                      className="dncp-input"
                      value={row.operation || 'EQUAL'}
                      onChange={(event) =>
                        updateDimensionFilter(index, {
                          operation: event.target.value,
                        })
                      }
                      aria-label={`Dimension filter ${index + 1} operation`}
                    >
                      {GA4_NUMERIC_OPERATIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </RuleField>
                )}
                <RuleField label={isList ? 'Values (comma-separated)' : 'Value'}>
                  <input
                    className="dncp-input"
                    value={row.value || ''}
                    onChange={(event) =>
                      updateDimensionFilter(index, { value: event.target.value })
                    }
                    placeholder={isList ? 'value1, value2' : 'Static value or {{ $json.field }}'}
                    aria-label={`Dimension filter ${index + 1} value`}
                  />
                </RuleField>
                {isNumeric && (
                  <RuleField label="Value type">
                    <select
                      className="dncp-input"
                      value={row.value_type || 'double'}
                      onChange={(event) =>
                        updateDimensionFilter(index, {
                          value_type: event.target.value,
                        })
                      }
                      aria-label={`Dimension filter ${index + 1} value type`}
                    >
                      <option value="double">Double</option>
                      <option value="integer">Integer</option>
                    </select>
                  </RuleField>
                )}
              </div>
              <div className="ga4-rule-footer">
                {(isString || isList) && (
                  <label className="ga4-inline-check">
                    <input
                      type="checkbox"
                      checked={Boolean(row.case_sensitive)}
                      onChange={(event) =>
                        updateDimensionFilter(index, {
                          case_sensitive: event.target.checked,
                        })
                      }
                    />
                    <span>Case sensitive</span>
                  </label>
                )}
                <label className="ga4-inline-check">
                  <input
                    type="checkbox"
                    checked={Boolean(row.negate)}
                    onChange={(event) =>
                      updateDimensionFilter(index, { negate: event.target.checked })
                    }
                  />
                  <span>Exclude (NOT)</span>
                </label>
                <button
                  type="button"
                  className="ghost small ga4-remove-btn"
                  onClick={() =>
                    update({
                      dimension_filters: dimensionFilters.filter(
                        (_item, rowIndex) => rowIndex !== index,
                      ),
                    })
                  }
                  aria-label={`Remove dimension filter ${index + 1}`}
                >
                  Remove
                </button>
              </div>
            </div>
          )
        })}
        <button
          type="button"
          className="ghost small ga4-add-btn"
          onClick={() =>
            update({
              dimension_filters: [...dimensionFilters, emptyDimensionFilter()],
            })
          }
          data-testid="ga4-add-dimension-filter"
        >
          + Add dimension filter
        </button>
      </section>

      <section
        className="ga4-builder-section"
        data-testid="ga4-metric-filters-section"
      >
        <div className="ga4-section-header">
          <div className="ga4-section-title">Metric filters</div>
          {metricFilters.length > 1 && (
            <label className="ga4-inline-select">
              <span>Combine with</span>
              <select
                className="dncp-input"
                value={metricFilterLogic}
                onChange={(event) =>
                  update({ metric_filter_logic: event.target.value })
                }
                aria-label="Metric filter logic"
              >
                <option value="and">AND</option>
                <option value="or">OR</option>
              </select>
            </label>
          )}
        </div>
        {metricFilters.length === 0 && (
          <p className="dncp-field-hint">
            No metric filters. Add one to keep rows where a metric meets a
            numeric condition.
          </p>
        )}
        {metricFilters.map((row, index) => {
          const filterType = row.filter_type || 'numeric'
          const isBetween = filterType === 'between'
          return (
            <div
              className="ga4-rule-card"
              key={index}
              data-testid={`ga4-metric-filter-${index}`}
            >
              <div className="ga4-rule-grid">
                <RuleField label="Metric">
                  <SearchableSelect
                    value={row.field || ''}
                    onChange={(next) => updateMetricFilter(index, { field: next })}
                    options={metricOptions}
                    placeholder="Search metrics"
                    searchPlaceholder="Search GA4 metrics."
                    emptyMessage="No metrics match. Type an API name."
                    allowCustom
                    customLabel="Use metric API name"
                    loading={metricsLoading}
                    maxDropdownHeight={220}
                  />
                </RuleField>
                <RuleField label="Filter type">
                  <select
                    className="dncp-input"
                    value={filterType}
                    onChange={(event) =>
                      updateMetricFilter(index, {
                        filter_type: event.target.value,
                      })
                    }
                    aria-label={`Metric filter ${index + 1} type`}
                  >
                    {GA4_METRIC_FILTER_TYPES.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </RuleField>
                {!isBetween && (
                  <RuleField label="Operation">
                    <select
                      className="dncp-input"
                      value={row.operation || 'GREATER_THAN'}
                      onChange={(event) =>
                        updateMetricFilter(index, {
                          operation: event.target.value,
                        })
                      }
                      aria-label={`Metric filter ${index + 1} operation`}
                    >
                      {GA4_NUMERIC_OPERATIONS.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </RuleField>
                )}
                {isBetween ? (
                  <>
                    <RuleField label="From value">
                      <input
                        className="dncp-input"
                        value={row.from_value || ''}
                        onChange={(event) =>
                          updateMetricFilter(index, {
                            from_value: event.target.value,
                          })
                        }
                        aria-label={`Metric filter ${index + 1} from value`}
                      />
                    </RuleField>
                    <RuleField label="To value">
                      <input
                        className="dncp-input"
                        value={row.to_value || ''}
                        onChange={(event) =>
                          updateMetricFilter(index, {
                            to_value: event.target.value,
                          })
                        }
                        aria-label={`Metric filter ${index + 1} to value`}
                      />
                    </RuleField>
                  </>
                ) : (
                  <RuleField label="Value">
                    <input
                      className="dncp-input"
                      value={row.value || ''}
                      onChange={(event) =>
                        updateMetricFilter(index, { value: event.target.value })
                      }
                      aria-label={`Metric filter ${index + 1} value`}
                    />
                  </RuleField>
                )}
                <RuleField label="Value type">
                  <select
                    className="dncp-input"
                    value={row.value_type || 'double'}
                    onChange={(event) =>
                      updateMetricFilter(index, {
                        value_type: event.target.value,
                      })
                    }
                    aria-label={`Metric filter ${index + 1} value type`}
                  >
                    <option value="double">Double</option>
                    <option value="integer">Integer</option>
                  </select>
                </RuleField>
              </div>
              <div className="ga4-rule-footer">
                <label className="ga4-inline-check">
                  <input
                    type="checkbox"
                    checked={Boolean(row.negate)}
                    onChange={(event) =>
                      updateMetricFilter(index, { negate: event.target.checked })
                    }
                  />
                  <span>Exclude (NOT)</span>
                </label>
                <button
                  type="button"
                  className="ghost small ga4-remove-btn"
                  onClick={() =>
                    update({
                      metric_filters: metricFilters.filter(
                        (_item, rowIndex) => rowIndex !== index,
                      ),
                    })
                  }
                  aria-label={`Remove metric filter ${index + 1}`}
                >
                  Remove
                </button>
              </div>
            </div>
          )
        })}
        <button
          type="button"
          className="ghost small ga4-add-btn"
          onClick={() =>
            update({ metric_filters: [...metricFilters, emptyMetricFilter()] })
          }
          data-testid="ga4-add-metric-filter"
        >
          + Add metric filter
        </button>
      </section>

      <section
        className="ga4-builder-section"
        data-testid="ga4-order-by-section"
      >
        <div className="ga4-section-title">Order by</div>
        {orderBy.length === 0 && (
          <p className="dncp-field-hint">
            No ordering. Add a metric or dimension sort to control row order.
          </p>
        )}
        {orderBy.map((row, index) => {
          const fieldType = row.field_type || 'metric'
          const options = fieldType === 'dimension' ? dimensionOptions : metricOptions
          const loading = fieldType === 'dimension' ? dimensionsLoading : metricsLoading
          return (
            <div
              className="ga4-rule-card"
              key={index}
              data-testid={`ga4-order-by-${index}`}
            >
              <div className="ga4-rule-grid">
                <RuleField label="Sort by">
                  <select
                    className="dncp-input"
                    value={fieldType}
                    onChange={(event) =>
                      updateOrderBy(index, {
                        field_type: event.target.value,
                        order_type:
                          event.target.value === 'dimension'
                            ? row.order_type || 'ALPHANUMERIC'
                            : row.order_type,
                      })
                    }
                    aria-label={`Order ${index + 1} field type`}
                  >
                    <option value="metric">Metric</option>
                    <option value="dimension">Dimension</option>
                  </select>
                </RuleField>
                <RuleField label={fieldType === 'dimension' ? 'Dimension' : 'Metric'}>
                  <SearchableSelect
                    value={row.field || ''}
                    onChange={(next) => updateOrderBy(index, { field: next })}
                    options={options}
                    placeholder={fieldType === 'dimension' ? 'Search dimensions' : 'Search metrics'}
                    searchPlaceholder="Search live metadata."
                    emptyMessage="No matches. Type an API name."
                    allowCustom
                    customLabel="Use API name"
                    loading={loading}
                    maxDropdownHeight={220}
                  />
                </RuleField>
                {fieldType === 'dimension' && (
                  <RuleField label="Dimension order">
                    <select
                      className="dncp-input"
                      value={row.order_type || 'ALPHANUMERIC'}
                      onChange={(event) =>
                        updateOrderBy(index, { order_type: event.target.value })
                      }
                      aria-label={`Order ${index + 1} dimension order`}
                    >
                      {GA4_DIMENSION_ORDER_TYPES.map((option) => (
                        <option key={option.value} value={option.value}>
                          {option.label}
                        </option>
                      ))}
                    </select>
                  </RuleField>
                )}
              </div>
              <div className="ga4-rule-footer">
                <label className="ga4-inline-check">
                  <input
                    type="checkbox"
                    checked={Boolean(row.desc)}
                    onChange={(event) =>
                      updateOrderBy(index, { desc: event.target.checked })
                    }
                  />
                  <span>Descending</span>
                </label>
                <button
                  type="button"
                  className="ghost small ga4-remove-btn"
                  onClick={() =>
                    update({
                      order_by: orderBy.filter(
                        (_item, rowIndex) => rowIndex !== index,
                      ),
                    })
                  }
                  aria-label={`Remove ordering ${index + 1}`}
                >
                  Remove
                </button>
              </div>
            </div>
          )
        })}
        <button
          type="button"
          className="ghost small ga4-add-btn"
          onClick={() => update({ order_by: [...orderBy, emptyOrderBy()] })}
          data-testid="ga4-add-order-by"
        >
          + Add ordering
        </button>
      </section>

      <details className="ga4-advanced" data-testid="ga4-advanced-options">
        <summary>Advanced GA4 query options</summary>
        <div className="ga4-advanced-body">
          {!isRealtime && (
            <RuleField label="Currency code">
              <input
                className="dncp-input"
                value={currencyCode}
                onChange={(event) =>
                  update({ currency_code: event.target.value })
                }
                placeholder="USD"
                aria-label="GA4 currency code"
                data-testid="ga4-currency-code"
              />
            </RuleField>
          )}
          <div>
            <div className="ga4-control-label">Metric aggregations</div>
            <div className="ga4-chip-row" role="group" aria-label="Metric aggregations">
              {GA4_METRIC_AGGREGATIONS.map((option) => {
                const active = metricAggregations.includes(option.value)
                return (
                  <button
                    type="button"
                    key={option.value}
                    className={`ga4-aggregation-chip${active ? ' is-active' : ''}`}
                    aria-pressed={active}
                    onClick={() => toggleAggregation(option.value)}
                  >
                    {option.label}
                  </button>
                )
              })}
            </div>
          </div>
          <Toggle
            checked={returnPropertyQuota}
            onChange={(checked) => update({ return_property_quota: checked })}
            label="Return property quota"
            hint="Include the property's current quota state in the API response."
            testId="ga4-return-quota-toggle"
          />
        </div>
      </details>

      <p className="ga4-builder-footnote">
        Need a GA4 field not shown here? Expand <strong>Advanced Options</strong>{' '}
        and edit <strong>Request body</strong>; its JSON is merged over the
        builder request.
      </p>
    </div>
  )
}
