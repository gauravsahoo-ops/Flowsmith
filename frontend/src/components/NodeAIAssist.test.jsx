import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import NodeAIAssist from './NodeAIAssist'
import {
  formatPreviewValue,
  hasMappingTargets,
  mergeMappingParameters,
  mergeSuggestedParameters,
} from '../utils/nodeAiAssist'

const NODE = {
  id: 'node_1',
  type: 'set_data',
  parameters: { fields: { greeting: '' } },
}

describe('NodeAIAssist', () => {
  it('renders collapsed by default', () => {
    const html = renderToStaticMarkup(React.createElement(NodeAIAssist, { node: NODE, workflowId: 'wf_1' }))
    expect(html).toContain('AI Assist')
    expect(html).toContain('Suggestions only')
    expect(html).not.toContain('Map fields')
  })

  it('renders all three assist modes when opened', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeAIAssist, { node: NODE, workflowId: 'wf_1', defaultOpen: true })
    )
    expect(html).toContain('Map fields')
    expect(html).toContain('Expression')
    expect(html).toContain('Configure')
    expect(html).toContain('Suggest mapping')
    expect(html).toContain('Nothing is saved until you apply and save.')
  })

  it('warns when the workflow has not been saved yet', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeAIAssist, { node: NODE, defaultOpen: true })
    )
    expect(html).toContain('Save the workflow before using field mapping.')
  })

  it('merges a mapping into an existing fields object without clobbering other fields', () => {
    const next = mergeMappingParameters(
      { fields: { greeting: 'hi', name: 'ada' }, other: 1 },
      { greeting: '{{ $json.name }}', email: '{{ $json.email }}' }
    )
    expect(next.fields).toEqual({
      greeting: '{{ $json.name }}',
      name: 'ada',
      email: '{{ $json.email }}',
    })
    expect(next.other).toBe(1)
  })

  it('merges a mapping into flat parameters when there is no fields object', () => {
    const next = mergeMappingParameters({ url: 'https://example.com' }, { url: '{{ $json.url }}' })
    expect(next).toEqual({ url: '{{ $json.url }}' })
  })

  it('merges suggested parameters over the current parameters', () => {
    const next = mergeSuggestedParameters({ method: 'GET', url: 'https://old' }, { url: 'https://new' })
    expect(next).toEqual({ method: 'GET', url: 'https://new' })
  })

  it('detects whether the node has anywhere to map data', () => {
    expect(hasMappingTargets({ fields: {} })).toBe(false)
    expect(hasMappingTargets({ fields: { greeting: '' } })).toBe(true)
    expect(hasMappingTargets({ url: '' })).toBe(true)
    expect(hasMappingTargets({})).toBe(false)
  })

  it('formats preview values for display', () => {
    expect(formatPreviewValue('ADA')).toBe('ADA')
    expect(formatPreviewValue({ a: 1 })).toBe('{"a":1}')
    expect(formatPreviewValue(null)).toBe('')
  })
})
