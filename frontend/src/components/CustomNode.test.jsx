import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

vi.mock('@xyflow/react', () => ({
  Handle: ({ id, type, 'aria-label': ariaLabel }) =>
    React.createElement('div', { 'data-handleid': id, 'data-handletype': type, 'aria-label': ariaLabel }),
  Position: { Left: 'left', Right: 'right', Top: 'top', Bottom: 'bottom' },
}))

import CustomNode from './CustomNode'
import { useWorkflowStore } from '../stores/workflowStore'

describe('CustomNode', () => {
  it('renders loop, if_condition, switch, and trigger nodes with accessible handle labels and no runtime errors', () => {
    useWorkflowStore.setState({
      catalog: [
        { type: 'if_condition', display_name: 'If', output_handles: ['true', 'false'] },
        { type: 'loop_over_items', display_name: 'Loop Over Items', output_handles: ['done', 'loop'] },
        { type: 'switch', display_name: 'Switch', output_handles: ['route_0', 'default'] },
        { type: 'manual_trigger', display_name: 'Manual Trigger', input_handles: [], output_handles: ['main'] },
      ],
      nodes: [],
      edges: [],
    })

    for (const [id, type] of [
      ['n_if', 'if_condition'],
      ['n_loop', 'loop_over_items'],
      ['n_sw', 'switch'],
      ['n_trig', 'manual_trigger'],
    ]) {
      const html = renderToStaticMarkup(
        React.createElement(CustomNode, {
          id,
          selected: false,
          data: { node: { id, type, parameters: {}, settings: {} } },
        }),
      )
      expect(html).toContain('role="group"')
      if (type === 'if_condition') {
        expect(html).toContain('Output true from')
        expect(html).toContain('Output false from')
      }
      if (type === 'loop_over_items') {
        expect(html).toContain('Loop')
        expect(html).toContain('Output done from')
        expect(html).toContain('Output loop from')
      }
    }
  })
})
