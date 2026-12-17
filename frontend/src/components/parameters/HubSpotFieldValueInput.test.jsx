import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import HubSpotFieldValueInput from './HubSpotFieldValueInput'

function render(field, value) {
  return renderToStaticMarkup(
    React.createElement(HubSpotFieldValueInput, {
      field,
      fieldName: field.name || 'prop',
      value,
      onChange: () => {},
      mapping: [],
    }),
  )
}

describe('HubSpotFieldValueInput', () => {
  it('renders an enumeration select with live options', () => {
    const html = render(
      {
        name: 'industry',
        label: 'Industry',
        type: 'enumeration',
        options: [
          { label: 'SaaS', value: 'SAAS' },
          { label: 'Retail', value: 'RETAIL' },
        ],
      },
      'SAAS',
    )
    expect(html).toContain('<select')
    expect(html).toContain('SaaS')
    expect(html).toContain('Retail')
    expect(html).toContain('selected=""')
    expect(html).toContain('title="Use an expression"')
  })

  it('keeps existing expressions in mapping input mode', () => {
    const html = render(
      {
        name: 'industry',
        label: 'Industry',
        type: 'enumeration',
        options: [{ label: 'SaaS', value: 'SAAS' }],
      },
      '{{ $json.industry }}',
    )
    expect(html).not.toContain('<select')
    expect(html).toContain('{{ $json.industry }}')
    expect(html).toContain('Use control')
  })

  it('renders number, boolean, date and datetime controls', () => {
    expect(render({ name: 'score', type: 'number' }, '42')).toContain('type="number"')
    const boolHtml = render({ name: 'flag', type: 'bool', options: [{ label: 'Yes', value: 'true' }, { label: 'No', value: 'false' }] }, 'false')
    expect(boolHtml).toContain('type="checkbox"')
    expect(boolHtml).toContain('No')
    expect(render({ name: 'day', type: 'date' }, '2026-12-31')).toContain('type="date"')
    expect(render({ name: 'stamp', type: 'datetime' }, '2026-12-31T12:30:00.000Z')).toContain('type="datetime-local"')
  })
})
