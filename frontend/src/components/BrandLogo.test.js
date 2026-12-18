import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { NodeIcon } from './NodeIcons'
import { getBrandLogo } from '../utils/brandLogoResolver'
import manifest from '../generated/brandLogos.json'

describe('Self-hosted brand mark system', () => {
  it('resolves every manifest connector to a local asset', () => {
    for (const key of Object.keys(manifest.logos)) {
      const entry = getBrandLogo({ type: key })
      expect(entry, key).toBeTruthy()
      expect(entry.entry.src).toMatch(/^\/brand-logos\//)
    }
  })

  it('renders a branded plate for a real connector', () => {
    const html = renderToStaticMarkup(React.createElement(NodeIcon, { type: 'salesforce', size: 32 }))
    expect(html).toContain('fs-brand-mark')
    expect(html).toContain('data-brand-key="salesforce"')
    expect(html).toContain('<img')
    expect(html).toContain('/brand-logos/')
  })

  it('resolves the official Emma\'s Diary logo by key and display name', () => {
    const byKey = getBrandLogo({ type: 'emmas_diary' })
    expect(byKey?.key).toBe('emmas_diary')
    expect(byKey?.entry.src).toBe('/brand-logos/official-emmas-diary.png')

    const byName = getBrandLogo({ name: "Emma's Diary" })
    expect(byName?.key).toBe('emmas_diary')

    const html = renderToStaticMarkup(
      React.createElement(NodeIcon, { type: 'emmas_diary', name: "Emma's Diary", size: 38 }),
    )
    expect(html).toContain('data-brand-key="emmas_diary"')
    expect(html).toContain('/brand-logos/official-emmas-diary.png')
  })

  it('keeps protocol and logic nodes on the semantic vector path', () => {
    const html = renderToStaticMarkup(React.createElement(NodeIcon, { type: 'http_request', size: 32 }))
    expect(html).toContain('<svg')
    expect(html).not.toContain('fs-brand-mark')
  })
})
