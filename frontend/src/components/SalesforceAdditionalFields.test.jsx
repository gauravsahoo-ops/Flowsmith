import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import SalesforceAdditionalFields from './SalesforceAdditionalFields'

function render(parameters = {}) {
  return renderToStaticMarkup(
    React.createElement(SalesforceAdditionalFields, {
      node: {
        id: 'sf-1',
        type: 'salesforce',
        parameters: {
          operation: 'update',
          resource: 'Account',
          object_name: 'Account',
          ...parameters,
        },
      },
      onParamsChange: () => {},
    }),
  )
}

describe('SalesforceAdditionalFields', () => {
  it('renders mapped record fields inside the standalone Fields card', () => {
    const html = render({
      record: { Name: 'Acme', Industry: 'Banking' },
    })

    expect(html).toContain('class="sf-additional"')
    expect(html).toContain('Fields')
    expect(html).toContain('(2)')
    expect(html).toContain('Custom Field 1')
    expect(html).toContain('Custom Field 2')
    expect(html).toContain('Expand all')
    expect(html).toContain('data-testid="sf-add-field"')
  })

  it('preserves a record expression string instead of rendering its characters as fields', () => {
    const expression = '{{ $json.record }}'
    const html = render({ record: expression })

    expect(html).toContain('data-testid="sf-fields-expression-note"')
    expect(html).toContain('data-testid="sf-replace-expression"')
    expect(html).toContain('Replace with fields')
    expect(html).not.toContain('class="sf-custom-field')
    expect(html).not.toContain('data-testid="sf-add-field"')
  })

  it('ignores non-object record values without throwing', () => {
    const html = render({ record: ['Name', 'Industry'] })
    expect(html).toContain('class="sf-additional"')
    expect(html).not.toContain('class="sf-custom-field')
    expect(html).toContain('data-testid="sf-add-field"')
  })
})
