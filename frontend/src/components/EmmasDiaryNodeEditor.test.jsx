import { describe, expect, it } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import EmmasDiaryNodeEditor from './EmmasDiaryNodeEditor'
import { emmasDiaryUrlForEnvironment, normalizeEmmasDiaryFields } from '../utils/emmasDiary'

function render(parameters = {}) {
  const node = {
    id: 'emmas_diary_1',
    type: 'emmas_diary',
    parameters: {
      environment: 'staging',
      operation: 'upsert_product',
      url: 'https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts',
      api_key: '',
      fields: {},
      ...parameters,
    },
  }
  return renderToStaticMarkup(
    React.createElement(EmmasDiaryNodeEditor, {
      node,
      onParamsChange: () => {},
      mapping: [],
    }),
  )
}

describe('EmmasDiaryNodeEditor', () => {
  it('renders the five requested fields in order without credentials', () => {
    const html = render()
    const environmentIndex = html.indexOf('data-testid="emmas-field-environment"')
    const methodIndex = html.indexOf('data-testid="emmas-field-method"')
    const urlIndex = html.indexOf('data-testid="emmas-field-url"')
    const apiKeyIndex = html.indexOf('data-testid="emmas-field-api_key"')
    const fieldsIndex = html.indexOf('data-testid="emmas-field-fields"')

    expect(environmentIndex).toBeGreaterThan(-1)
    expect(environmentIndex).toBeLessThan(methodIndex)
    expect(methodIndex).toBeLessThan(urlIndex)
    expect(urlIndex).toBeLessThan(apiKeyIndex)
    expect(apiKeyIndex).toBeLessThan(fieldsIndex)

    expect(html).toContain('Environment')
    expect(html).toContain('<option value="staging" selected="">Staging</option>')
    expect(html).toContain('<option value="production">Production</option>')
    expect(html).toContain('Method')
    expect(html).toContain('<option value="upsert_product" selected="">Upsert Product</option>')
    expect(html).toContain('URL')
    expect(html).toContain('https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts')
    expect(html).toContain('API Key')
    expect(html).toContain('type="password"')
    expect(html).toContain('Fields')
    expect(html).toContain('+ Add field')
    expect(html).not.toContain('Authentication')
    expect(html).not.toContain('Configure Credentials')
  })

  it('auto-fills the production URL when production is selected', () => {
    const html = render({ environment: 'production' })
    expect(html).toContain('https://eapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts')
    expect(html).not.toContain('https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts')
    expect(html).toMatch(/<option value="production" selected="">Production<\/option>/)
  })

  it('renders mapped product fields with names and values', () => {
    const html = render({
      fields: {
        ProductMerchantID: '{{ $json.SKU }}',
        Title: 'Test Product',
      },
    })
    expect(html).toContain('ProductMerchantID')
    expect(html).toContain('{{ $json.SKU }}')
    expect(html).toContain('Title')
    expect(html).toContain('Test Product')
    expect(html).toContain('data-testid="emmas-field-row-0"')
    expect(html).toContain('data-testid="emmas-field-row-1"')
  })

  it('resolves environment URLs and normalizes field values', () => {
    expect(emmasDiaryUrlForEnvironment('staging')).toBe(
      'https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts',
    )
    expect(emmasDiaryUrlForEnvironment('production')).toBe(
      'https://eapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts',
    )
    expect(emmasDiaryUrlForEnvironment('unknown')).toBe(
      'https://stagingeapi.emmasdiary.co.uk/v1/shop.asmx/pushproducts',
    )
    expect(normalizeEmmasDiaryFields('{"Title":"x"}')).toEqual({ Title: 'x' })
    expect(normalizeEmmasDiaryFields('not-json')).toEqual({})
    expect(normalizeEmmasDiaryFields(['Title'])).toEqual({})
  })
})
