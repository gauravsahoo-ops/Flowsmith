import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import NodeOutputDataModal from './NodeOutputDataModal'

vi.mock('../api', () => ({
  api: {
    getExecutionNodeOutputMeta: vi.fn(),
    getExecutionNodeOutputPage: vi.fn(),
    downloadExecutionNodeOutput: vi.fn(),
  },
}))

describe('NodeOutputDataModal', () => {
  it('renders nothing when closed', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeOutputDataModal, {
        open: false,
        onClose: () => {},
        executionId: 'exec_1',
        nodeId: 'node_1',
      }),
    )
    expect(html).toBe('')
  })

  it('renders the paged data modal shell with download actions', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeOutputDataModal, {
        open: true,
        onClose: () => {},
        executionId: 'exec_1',
        nodeId: 'if_condition_1',
        nodeLabel: 'If Condition',
      }),
    )
    expect(html).toContain('Execution output data')
    expect(html).toContain('If Condition')
    expect(html).toContain('Download JSON')
    expect(html).toContain('NDJSON')
    expect(html).toContain('CSV')
    expect(html).not.toContain('<table')
  })
})
