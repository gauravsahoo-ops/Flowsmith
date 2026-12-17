import { describe, expect, it } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import GoogleSheetsFilters from './GoogleSheetsFilters'
import HubSpotSearchFilters from './HubSpotSearchFilters'
import SalesforceQueryBuilder, { buildSalesforceSoql } from '../SalesforceQueryBuilder'

describe('GoogleSheetsFilters', () => {
  it('renders column/value rows with add and remove controls', () => {
    const html = renderToStaticMarkup(
      React.createElement(GoogleSheetsFilters, {
        value: [{ column: 'Status', value: 'Active' }],
        onChange: () => {},
        mapping: [],
      }),
    )
    expect(html).toContain('data-testid="gs-filters-editor"')
    expect(html).toContain('Row filters')
    expect(html).toContain('data-testid="gs-filter-0"')
    expect(html).toContain('value="Status"')
    expect(html).toContain('value="Active"')
    expect(html).toContain('data-testid="gs-add-filter"')
    expect(html).toContain('aria-label="Remove filter 1"')
  })

  it('renders empty state and validation error', () => {
    const html = renderToStaticMarkup(
      React.createElement(GoogleSheetsFilters, {
        value: [],
        onChange: () => {},
        error: 'Filter column is required.',
      }),
    )
    expect(html).toContain('No filters yet')
    expect(html).toContain('Filter column is required.')
    expect(html).toContain('data-testid="dncp-error-filters"')
  })
})

describe('HubSpotSearchFilters', () => {
  it('renders filter groups, operators, and add controls', () => {
    const html = renderToStaticMarkup(
      React.createElement(HubSpotSearchFilters, {
        value: [{
          filters: [
            { property_name: 'email', operator: 'EQ', value: 'a@b.com' },
            { property_name: 'lastmodifieddate', operator: 'HAS_PROPERTY', value: '' },
          ],
        }],
        onChange: () => {},
        objectName: 'contacts',
      }),
    )
    expect(html).toContain('data-testid="hs-search-filters-editor"')
    expect(html).toContain('data-testid="hs-filter-group-0"')
    expect(html).toContain('data-testid="hs-filter-0-0"')
    expect(html).toContain('data-testid="hs-filter-0-1"')
    expect(html).toContain('Contains token')
    expect(html).toContain('Is known')
    expect(html).toContain('data-testid="hs-add-filter-0"')
    expect(html).toContain('data-testid="hs-add-filter-group"')
    // HAS_PROPERTY hides the value editor
    const secondFilter = html.split('data-testid="hs-filter-0-1"')[1] || ''
    expect(secondFilter.slice(0, 400)).not.toContain('Value')
  })
})

describe('SalesforceQueryBuilder', () => {
  it('builds SOQL with AND/OR, IN, CONTAINS, order and limit', () => {
    expect(buildSalesforceSoql({
      fields: 'Id, Name',
      conditions: [
        { field: 'Name', operator: 'CONTAINS', value: 'Acme' },
        { field: 'AnnualRevenue', operator: '>=', value: 100 },
      ],
      filter_logic: 'AND',
      order_by: 'Name ASC',
      limit: 5,
    }, 'Account')).toBe(
      "SELECT Id, Name FROM Account WHERE Name LIKE '%Acme%' AND AnnualRevenue >= 100 ORDER BY Name ASC LIMIT 5",
    )

    expect(buildSalesforceSoql({
      fields: 'Id',
      conditions: [
        { field: 'Industry', operator: 'IN', value: 'Tech, Finance' },
        { field: 'Name', operator: '!=', value: "O'Brien" },
      ],
      filter_logic: 'OR',
    }, 'Account')).toBe(
      "SELECT Id FROM Account WHERE Industry IN ('Tech', 'Finance') OR Name != 'O\\'Brien'",
    )
  })

  it('uses object defaults and renders the generated SOQL preview', () => {
    expect(buildSalesforceSoql({}, 'Task')).toContain('SELECT Id, Subject, Status, Priority, LastModifiedDate FROM Task')
    const html = renderToStaticMarkup(
      React.createElement(SalesforceQueryBuilder, {
        params: {
          fields: 'Id, Name',
          conditions: [{ field: 'Name', operator: '=', value: 'Acme' }],
          filter_logic: 'AND',
        },
        objectName: 'Account',
        onParamsChange: () => {},
      }),
    )
    expect(html).toContain('data-testid="sf-query-builder"')
    expect(html).toContain('data-testid="sf-condition-0"')
    expect(html).toContain('data-testid="sf-add-condition"')
    expect(html).toContain('data-testid="sf-query-preview"')
    expect(html).toContain("SELECT Id, Name FROM Account WHERE Name = &#x27;Acme&#x27;")
  })
})
