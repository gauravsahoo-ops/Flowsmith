import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import HubSpotFields from './HubSpotFields'

function render(overrides = {}) {
  return renderToStaticMarkup(
    React.createElement(HubSpotFields, {
      value: {},
      onChange: () => {},
      objectName: 'contacts',
      credentialId: 'cred-1',
      ...overrides,
    }),
  )
}

describe('HubSpotFields', () => {
  it('renders inline Fields with mapped rows, add button and raw fallback', () => {
    const html = render({
      value: { email: '{{ $json.email }}', firstname: 'Ada' },
    })

    expect(html).toContain('data-testid="hs-fields-editor"')
    expect(html).toContain('Fields')
    expect(html).toContain('Custom Field 1')
    expect(html).toContain('aria-expanded="false"')
    expect(html).toContain('data-testid="hs-field-email"')
    expect(html).toContain('data-testid="hs-field-firstname"')
    expect(html).toContain('{{ $json.email }}')
    expect(html).toContain('Raw JSON / expression')
    expect(html).not.toContain('Map fields')
    expect(html.indexOf('hs-field-email')).toBeLessThan(html.indexOf('data-testid="hs-add-field"'))
  })

  it('marks required fields and surfaces validation errors', () => {
    const html = render({
      value: { email: 'a@b.com' },
      required: true,
      error: 'Properties is required.',
    })

    expect(html).toContain('dncp-required-mark')
    expect(html).toContain('data-testid="dncp-error-properties"')
    expect(html).toContain('Properties is required.')
  })

  it('keeps an existing expression intact and offers replacing it with fields', () => {
    const html = render({
      value: '{{ $node.start.json.company_properties }}',
    })

    expect(html).toContain('data-testid="hs-fields-expression-note"')
    expect(html).toContain('data-testid="hs-replace-expression"')
    expect(html).toContain('Replace with fields')
    expect(html).toContain('{{ $node.start.json.company_properties }}')
    expect(html).not.toContain('data-testid="hs-add-field"')
  })

  it('asks for an object type before discovery can run', () => {
    const html = render({ objectName: '' })
    expect(html).toContain('Choose an object type first')
  })
})
