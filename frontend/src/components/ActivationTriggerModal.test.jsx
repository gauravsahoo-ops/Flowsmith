import { describe, expect, it, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'

vi.mock('react-dom', async (importOriginal) => {
  const actual = await importOriginal()
  return {
    ...actual,
    createPortal: (node) => node,
  }
})

import ActivationTriggerModal from './ActivationTriggerModal'

if (typeof globalThis.document === 'undefined') {
  globalThis.document = { body: {} }
}

const readiness = {
  can_activate: false,
  manual_run_available: true,
  workflow_id: 'wf_1',
  workflow_name: 'Order sync',
  recommended_triggers: [
    {
      type: 'schedule',
      label: 'Schedule Trigger',
      category: 'Time',
      description: 'Run automatically at a set time or interval.',
      reason: 'This workflow looks like recurring data work.',
      recommended: true,
      confidence: 0.9,
    },
    {
      type: 'webhook',
      label: 'Webhook Trigger',
      category: 'Event',
      description: 'Start the moment another system sends an event.',
      reason: 'Inbound events fit here.',
      recommended: false,
      confidence: 0.6,
    },
  ],
}

describe('ActivationTriggerModal', () => {
  it('renders nothing when closed', () => {
    const html = renderToStaticMarkup(
      React.createElement(ActivationTriggerModal, {
        open: false,
        workflowId: 'wf_1',
        workflowName: 'Order sync',
        readiness,
        onClose: vi.fn(),
        onActivated: vi.fn(),
      }),
    )
    expect(html).toBe('')
  })

  it('renders the recommended trigger and one-click activation action', () => {
    const html = renderToStaticMarkup(
      React.createElement(ActivationTriggerModal, {
        open: true,
        workflowId: 'wf_1',
        workflowName: 'Order sync',
        readiness,
        onClose: vi.fn(),
        onActivated: vi.fn(),
      }),
    )
    expect(html).toContain('Add a trigger to activate')
    expect(html).toContain('Order sync')
    expect(html).toContain('Manual runs stay available')
    expect(html).toContain('Schedule Trigger')
    expect(html).toContain('Best match')
    expect(html).toContain('Webhook Trigger')
    expect(html).toContain('Add Schedule Trigger &amp; activate')
    expect(html).toContain('Keep manual only')
    expect(html).toContain('Preview next runs')
    expect(html).toContain('Trigger Interval')
    expect(html).toContain('Asia/Kolkata')
    expect(html).toContain('Runs on the schedule configured above.')
    expect(html).not.toContain('The default schedule is daily at 00:00 UTC')
  })
})
