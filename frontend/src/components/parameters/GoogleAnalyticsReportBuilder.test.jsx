import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import GoogleAnalyticsReportBuilder from './GoogleAnalyticsReportBuilder'
import { normalizeGA4List } from '../../utils/googleAnalyticsBuilder'

const metricOptions = [
  { label: 'Active users', value: 'activeUsers' },
  { label: 'Sessions', value: 'sessions' },
]
const dimensionOptions = [
  { label: 'Date', value: 'date' },
  { label: 'Country', value: 'country' },
]

function render(props = {}) {
  return renderToStaticMarkup(
    React.createElement(GoogleAnalyticsReportBuilder, {
      operation: 'run_report',
      params: {
        property_id: '571143877',
        date_range: 'last_7_days',
        metrics: ['activeUsers'],
        dimensions: ['date'],
      },
      onChange: () => {},
      propertyId: '571143877',
      metricOptions,
      dimensionOptions,
      ...props,
    }),
  )
}

describe('GoogleAnalyticsReportBuilder', () => {
  it('renders the guided GA4 report sections with default values', () => {
    const html = render()

    expect(html).toContain('data-testid="ga4-report-builder"')
    expect(html).toContain('GA4 report builder')
    expect(html).toContain('Standard report')
    expect(html).toContain('data-testid="ga4-date-range-section"')
    expect(html).toContain('data-testid="ga4-metrics-section"')
    expect(html).toContain('data-testid="ga4-dimensions-section"')
    expect(html).toContain('data-testid="ga4-options-section"')
    expect(html).toContain('data-testid="ga4-dimension-filters-section"')
    expect(html).toContain('data-testid="ga4-metric-filters-section"')
    expect(html).toContain('data-testid="ga4-order-by-section"')
    expect(html).toContain('Active users')
    expect(html).toContain('Date')
    expect(html).toContain('2 metrics loaded from GA4 metadata.')
    expect(html).toContain('2 dimensions loaded from GA4 metadata.')
    expect(html).toContain('Fetch all rows (auto-paginate)')
  })

  it('shows custom date inputs when date_range is custom', () => {
    const html = render({
      params: {
        property_id: '571143877',
        date_range: 'custom',
        start_date: '2026-01-01',
        end_date: '2026-01-31',
        metrics: ['activeUsers'],
      },
    })

    expect(html).toContain('data-testid="ga4-start-date"')
    expect(html).toContain('data-testid="ga4-end-date"')
    expect(html).toContain('2026-01-01')
    expect(html).toContain('2026-01-31')
  })

  it('flags a custom date range whose start is after its end', () => {
    const html = render({
      params: {
        property_id: '571143877',
        date_range: 'custom',
        start_date: '2026-02-01',
        end_date: '2026-01-01',
        metrics: ['activeUsers'],
      },
    })

    expect(html).toContain('data-testid="ga4-custom-date-error"')
    expect(html).toContain('Start date cannot be after end date.')
  })

  it('renders realtime mode without standard-report-only controls', () => {
    const html = render({
      operation: 'run_realtime_report',
      params: {
        property_id: '571143877',
        metrics: ['activeUsers'],
      },
    })

    expect(html).toContain('Realtime report')
    expect(html).not.toContain('data-testid="ga4-date-range-section"')
    expect(html).not.toContain('data-testid="ga4-keep-empty-toggle"')
    expect(html).not.toContain('data-testid="ga4-currency-code"')
  })

  it('renders configured filters, ordering, and metadata state', () => {
    const html = render({
      params: {
        property_id: '571143877',
        metrics: ['activeUsers'],
        dimensions: ['country'],
        limit: 25,
        return_all: true,
        metric_aggregations: ['TOTAL'],
        dimension_filter_logic: 'or',
        dimension_filters: [
          {
            field: 'country',
            filter_type: 'string',
            match_type: 'CONTAINS',
            value: 'United',
            case_sensitive: false,
            negate: false,
          },
          {
            field: 'date',
            filter_type: 'in_list',
            value: '2026-01-01,2026-01-02',
            case_sensitive: true,
          },
        ],
        metric_filters: [
          {
            field: 'activeUsers',
            filter_type: 'numeric',
            operation: 'GREATER_THAN',
            value: '5',
            value_type: 'integer',
            negate: true,
          },
          {
            field: 'sessions',
            filter_type: 'between',
            from_value: '1',
            to_value: '100',
            value_type: 'double',
          },
        ],
        order_by: [
          {
            field_type: 'dimension',
            field: 'country',
            desc: false,
            order_type: 'ALPHANUMERIC',
          },
          { field_type: 'metric', field: 'activeUsers', desc: true },
        ],
      },
      metricsLoading: true,
      dimensionsError: 'metadata timeout',
    })

    expect(html).toContain('data-testid="ga4-dimension-filter-0"')
    expect(html).toContain('data-testid="ga4-dimension-filter-1"')
    expect(html).toContain('data-testid="ga4-metric-filter-0"')
    expect(html).toContain('data-testid="ga4-metric-filter-1"')
    expect(html).toContain('data-testid="ga4-order-by-0"')
    expect(html).toContain('data-testid="ga4-order-by-1"')
    expect(html).toContain('United')
    expect(html).toContain('2026-01-01,2026-01-02')
    expect(html).toContain('Between')
    expect(html).toContain('Loading metrics from GA4 metadata...')
    expect(html).toContain('Live dimensions unavailable: metadata timeout')
    expect(html).toContain('aria-pressed="true"')
    // Return-all mode hides manual offset and relabels limit as page size.
    expect(html).not.toContain('data-testid="ga4-offset-input"')
    expect(html).toContain('Page size (limit)')
  })

  it('flags an empty metric selection', () => {
    const html = render({
      params: {
        property_id: '571143877',
        metrics: [],
      },
      metricOptions: [],
    })

    expect(html).toContain('data-testid="ga4-metrics-error"')
    expect(html).toContain('Add at least one metric')
  })

  it('normalizes list values from legacy comma-separated node parameters', () => {
    expect(normalizeGA4List('activeUsers, sessions')).toEqual([
      'activeUsers',
      'sessions',
    ])
    expect(normalizeGA4List(undefined, ['activeUsers'])).toEqual(['activeUsers'])
  })
})
