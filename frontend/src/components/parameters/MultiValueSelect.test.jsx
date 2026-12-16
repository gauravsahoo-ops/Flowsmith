import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import MultiValueSelect from './MultiValueSelect'

describe('MultiValueSelect', () => {
  it('renders selected values as removable chips and reuses the searchable picker', () => {
    const html = renderToStaticMarkup(
      React.createElement(MultiValueSelect, {
        values: ['email', 'firstname'],
        onChange: () => {},
        options: [
          { value: 'email', label: 'Email' },
          { value: 'firstname', label: 'First Name' },
          { value: 'lastname', label: 'Last Name' },
        ],
        placeholder: 'Add properties…',
      }),
    )

    expect(html).toContain('data-testid="multi-value-select"')
    expect(html).toContain('multi-value-chip')
    expect(html).toContain('Email')
    expect(html).toContain('First Name')
    expect(html).toContain('aria-label="Remove Email"')
    expect(html).toContain('aria-label="Remove First Name"')
    expect(html).toContain('Add properties…')
  })

  it('renders the picker with a placeholder when nothing is selected', () => {
    const html = renderToStaticMarkup(
      React.createElement(MultiValueSelect, {
        values: [],
        onChange: () => {},
        options: [],
        placeholder: 'Choose fields…',
      }),
    )

    expect(html).toContain('searchable-select')
    expect(html).toContain('Choose fields…')
    expect(html).not.toContain('multi-value-chips')
  })
})
