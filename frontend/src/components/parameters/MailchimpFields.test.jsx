import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import MailchimpFields from './MailchimpFields'
import MailchimpFieldValueInput from './MailchimpFieldValueInput'

function render(overrides = {}) {
  return renderToStaticMarkup(
    React.createElement(MailchimpFields, {
      value: {},
      onChange: () => {},
      listId: 'AUD1',
      credentialId: 'cred-1',
      ...overrides,
    }),
  )
}

describe('MailchimpFields', () => {
  it('renders inline Fields with mapped merge-field rows, add button and raw fallback', () => {
    const html = render({
      value: {
        FNAME: '{{ $json.first_name }}',
        LNAME: 'Lovelace',
        ADDRESS: { addr1: '1 Main St', city: 'London' },
      },
    })

    expect(html).toContain('data-testid="mc-fields-editor"')
    expect(html).toContain('Fields')
    expect(html).toContain('(3)')
    expect(html).toContain('Custom Field 1')
    expect(html).toContain('data-testid="mc-field-FNAME"')
    expect(html).toContain('data-testid="mc-field-LNAME"')
    expect(html).toContain('data-testid="mc-field-ADDRESS"')
    expect(html).toContain('FNAME')
    expect(html).toContain('Lovelace')
    expect(html).toContain('Raw JSON / expression')
    expect(html).toContain('data-testid="mc-add-field"')
    expect(html.indexOf('mc-field-FNAME')).toBeLessThan(html.indexOf('data-testid="mc-add-field"'))
  })

  it('marks required fields and surfaces validation errors', () => {
    const html = render({
      value: { FNAME: 'Ada' },
      required: true,
      error: 'Merge fields is required.',
    })

    expect(html).toContain('dncp-required-mark')
    expect(html).toContain('data-testid="dncp-error-merge_fields"')
    expect(html).toContain('Merge fields is required.')
  })

  it('keeps an existing expression intact and offers replacing it with fields', () => {
    const html = render({
      value: '{{ $json.merge_fields }}',
    })

    expect(html).toContain('data-testid="mc-fields-expression-note"')
    expect(html).toContain('data-testid="mc-replace-expression"')
    expect(html).toContain('Replace with fields')
    expect(html).toContain('{{ $json.merge_fields }}')
    expect(html).not.toContain('data-testid="mc-add-field"')
  })

  it('prompts for an audience and lists fallback standard fields before discovery', () => {
    const html = render({ listId: '' })
    expect(html).toContain('Choose an audience to load all Mailchimp merge fields')
    expect(html).toContain('No fields mapped yet')
  })
})

describe('MailchimpFieldValueInput', () => {
  it('expands ADDRESS into its six structured subfields', () => {
    const html = renderToStaticMarkup(
      React.createElement(MailchimpFieldValueInput, {
        field: { name: 'ADDRESS', label: 'Address', type: 'address' },
        fieldName: 'ADDRESS',
        value: { addr1: '1 Main St', city: 'London' },
        onChange: () => {},
      }),
    )

    expect(html).toContain('data-testid="mc-address-grid-ADDRESS"')
    expect(html).toContain('Address line 1')
    expect(html).toContain('ZIP / Postal code')
    expect(html).toContain('Country')
    expect(html).toContain('1 Main St')
    expect(html).toContain('London')
  })

  it('keeps an ADDRESS expression intact with a switch back to structured fields', () => {
    const html = renderToStaticMarkup(
      React.createElement(MailchimpFieldValueInput, {
        field: { name: 'ADDRESS', label: 'Address', type: 'address' },
        fieldName: 'ADDRESS',
        value: '{{ $json.address }}',
        onChange: () => {},
      }),
    )

    expect(html).toContain('data-testid="mc-address-expression-ADDRESS"')
    expect(html).toContain('{{ $json.address }}')
    expect(html).toContain('Use address fields')
  })

  it('renders a mapping input for regular merge tags', () => {
    const html = renderToStaticMarkup(
      React.createElement(MailchimpFieldValueInput, {
        field: { name: 'FNAME', label: 'First Name', type: 'text' },
        fieldName: 'FNAME',
        value: 'Ada',
        onChange: () => {},
      }),
    )

    expect(html).toContain('Value for First Name')
    expect(html).toContain('Ada')
  })
})
