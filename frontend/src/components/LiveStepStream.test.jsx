import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'

import LiveStepStream from './LiveStepStream'

describe('LiveStepStream', () => {
  it('renders input, output and metadata inline for each step', () => {
    const nodeMap = new Map([
      ['set', { name: 'Set Data', type: 'set_data' }],
    ])
    const html = renderToStaticMarkup(
      <LiveStepStream
        steps={[
          {
            step_id: 'stp_1_set',
            node_id: 'set',
            node_type: 'set_data',
            status: 'success',
            duration_ms: 12,
            started_at: '2026-12-05T00:00:00Z',
            inputs: { main: [{ value: 'in' }] },
            outputs: { main: [{ value: 'out' }] },
            attempts: 1,
            retries: 0,
            note: 'Finished successfully',
          },
        ]}
        nodeMap={nodeMap}
      />,
    )
    expect(html).toContain('Set Data')
    expect(html).toContain('Input')
    expect(html).toContain('Output')
    expect(html).toContain('value')
    expect(html).toContain('12ms')
    expect(html).toContain('Finished successfully')
  })

  it('shows an empty state before the first step', () => {
    const html = renderToStaticMarkup(<LiveStepStream steps={[]} nodeMap={new Map()} />)
    expect(html).toContain('No steps yet')
  })

  it('windows large runs and offers to load earlier steps', () => {
    const steps = Array.from({ length: 300 }, (_, index) => ({
      step_id: `stp_${index}`,
      node_id: 'set',
      node_type: 'set_data',
      status: 'success',
      duration_ms: index,
      inputs: { main: [{ index }] },
      outputs: { main: [{ index }] },
    }))
    const html = renderToStaticMarkup(<LiveStepStream steps={steps} nodeMap={new Map()} />)
    expect((html.match(/class="live-step-card/g) || []).length).toBe(120)
    expect(html).toContain('Show earlier 180 steps')
  })
})
