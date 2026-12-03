import { describe, expect, it } from 'vitest'
import { connectorSummaryText, summarizeConnectors } from './connectorStats'

describe('connectorStats', () => {
  it('separates native, native alias, generated, and catalog-only connectors', () => {
    const summary = summarizeConnectors([
      { connector_key: 'salesforce', metadata: {} },
      { connector_key: 'httpbin', metadata: { source: 'openapi-import' } },
      {
        connector_key: 'aggregate',
        metadata: { implementation: 'native_alias' },
      },
      {
        connector_key: 'cron',
        metadata: { implementation: 'native_trigger' },
      },
      {
        connector_key: 'active_campaign',
        metadata: { implementation: 'catalog_only', requires_endpoint: true },
      },
    ])

    expect(summary).toEqual({
      total: 5,
      native: 1,
      nativeAliases: 2,
      generated: 1,
      catalogOnly: 1,
    })
    expect(connectorSummaryText(summary)).toContain('5 visible connectors')
    expect(connectorSummaryText(summary)).toContain('2 native aliases')
    expect(connectorSummaryText(summary)).toContain('1 visible catalog-only')
  })

  it('does not render a zero catalog-only count', () => {
    const summary = summarizeConnectors([
      { connector_key: 'salesforce', metadata: {} },
      { connector_key: 'httpbin', metadata: { source: 'openapi-import' } },
    ])
    expect(connectorSummaryText(summary)).not.toContain('catalog-only')
    expect(connectorSummaryText(summary)).not.toContain('native aliases')
  })

  it('omits zero generated, alias, and catalog-only counts', () => {
    const summary = summarizeConnectors([
      { connector_key: 'salesforce', metadata: {} },
    ])
    expect(connectorSummaryText(summary)).toBe('1 visible connectors: 1 native.')
  })

  it('does not count missing connectors', () => {
    expect(summarizeConnectors([null, undefined])).toEqual({
      total: 0,
      native: 0,
      nativeAliases: 0,
      generated: 0,
      catalogOnly: 0,
    })
    expect(connectorSummaryText({ total: 0 })).toMatch(/loading/i)
  })
})
