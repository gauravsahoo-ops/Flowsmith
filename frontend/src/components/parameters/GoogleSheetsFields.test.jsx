import { describe, expect, it } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import GoogleSheetsFields from './GoogleSheetsFields'

function render(overrides = {}) {
  return renderToStaticMarkup(
    React.createElement(GoogleSheetsFields, {
      value: {},
      legacyValues: [],
      range: 'Sheet1!A2:S1000',
      onChange: () => {},
      ...overrides,
    }),
  )
}

describe('GoogleSheetsFields', () => {
  it('renders column cards from the column map with add button', () => {
    const html = render({
      value: {
        '1': '{{ $json.ProductMerchantID }}',
        '3': '{{ $json.Title }}',
      },
    })

    expect(html).toContain('data-testid="gs-fields-editor"')
    expect(html).toContain('Columns and values')
    expect(html).toContain('(2)')
    expect(html).toContain('Column 1')
    expect(html).toContain('Column 3')
    expect(html).toContain('data-testid="gs-column-1"')
    expect(html).toContain('data-testid="gs-column-3"')
    expect(html).toContain('data-testid="gs-add-column"')
    expect(html).toContain('Expand all')
  })

  it('shows legacy row values as numbered column cards', () => {
    const html = render({
      value: {},
      legacyValues: ['{{ $json.a }}', '{{ $json.b }}'],
    })

    expect(html).toContain('Column 1')
    expect(html).toContain('Column 2')
    expect(html).toContain('data-testid="gs-column-1"')
    expect(html).toContain('data-testid="gs-column-2"')
  })

  it('renders the required marker, empty hint and validation error', () => {
    const html = render({
      required: true,
      error: 'At least one column is required.',
    })

    expect(html).toContain('dncp-required-mark')
    expect(html).toContain('No columns mapped yet')
    expect(html).toContain('data-testid="dncp-error-columns"')
    expect(html).toContain('At least one column is required.')
  })

  it('expands a column card into column selector and dynamic value input', () => {
    const html = render({
      value: { '1': '{{ $json.name }}' },
      defaultExpanded: true,
    })

    expect(html).toContain('Column selector for column 1')
    expect(html).toContain('Value')
  })
})
