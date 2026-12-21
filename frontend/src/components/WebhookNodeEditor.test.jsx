import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import WebhookNodeEditor from './WebhookNodeEditor'

describe('WebhookNodeEditor Component', () => {
  it('renders endpoint configuration with path and method', () => {
    const node = {
      id: 'webhook_1',
      parameters: {
        path: 'stripe-event',
        method: 'POST',
        respond: false,
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node,
        onParamsChange: () => {},
        workflowId: 'wf-123',
      })
    )

    expect(html).toContain('stripe-event')
    expect(html).toContain('POST')
    expect(html).toContain('Public Webhook Endpoint')
    expect(html).toContain('Listen for Test Event')
    expect(html).toContain('Dispatch Test Webhook')
    expect(html).toContain('cURL &amp; Code Snippet Generator')
  })

  it('renders GitLab provider registration fields', () => {
    const node = {
      id: 'gitlab_1',
      type: 'gitlab_trigger',
      parameters: {
        path: 'gitlab-events',
        method: 'POST',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node,
        onParamsChange: () => {},
        workflowId: 'wf-789',
      })
    )

    expect(html).toContain('GitLab Provider Webhook')
    expect(html).toContain('Project (group/project)')
    expect(html).toContain('Events (comma-separated)')
    expect(html).toContain('Webhook token (optional; generated if left blank)')
    expect(html).toContain('Register with GitLab')
  })

  it('renders HubSpot provider registration fields', () => {
    const node = {
      id: 'hubspot_trigger_1',
      type: 'hubspot_trigger',
      parameters: {
        path: 'hubspot-events',
        method: 'POST',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node,
        onParamsChange: () => {},
        workflowId: 'wf-hs',
      })
    )

    expect(html).toContain('HubSpot Provider Webhook')
    expect(html).toContain('Event types (comma-separated)')
    expect(html).toContain('contact.propertyChange:email')
    expect(html).toContain('Max concurrent requests (optional)')
    expect(html).toContain('Register with HubSpot')
  })

  it('renders synchronous response checkbox and snippet tabs', () => {
    const node = {
      id: 'webhook_2',
      parameters: {
        path: 'orders',
        method: 'GET',
        respond: true,
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node,
        onParamsChange: () => {},
        workflowId: 'wf-456',
      })
    )

    expect(html).toContain('orders')
    expect(html).toContain('Wait for execution and return synchronous response')
    expect(html).toContain('JavaScript (Fetch)')
    expect(html).toContain('Python (Requests)')
  })

  it('renders concurrent webhook queueing option for overlap_policy', () => {
    const baseHtml = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node: {
          id: 'webhook_3',
          parameters: {
            path: 'queue-hook',
            method: 'POST',
            overlap_policy: 'skip',
          },
        },
        onParamsChange: () => {},
        workflowId: 'wf-q1',
      })
    )
    expect(baseHtml).toContain('Queue concurrent deliveries instead of skipping while a run is active')

    const queuedHtml = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node: {
          id: 'webhook_4',
          parameters: {
            path: 'queue-hook',
            method: 'POST',
            overlap_policy: 'queue',
          },
        },
        onParamsChange: () => {},
        workflowId: 'wf-q2',
      })
    )
    expect(queuedHtml).toContain('Queue concurrent deliveries instead of skipping while a run is active')
    expect(queuedHtml).toContain('checked=""')
  })

  it('renders webhook secret control and authenticates generated snippets', () => {
    const html = renderToStaticMarkup(
      React.createElement(WebhookNodeEditor, {
        node: {
          id: 'webhook_5',
          type: 'webhook',
          parameters: {
            path: 'secured-hook',
            method: 'POST',
            secret: 'test-secret-token-123',
          },
        },
        onParamsChange: () => {},
        workflowId: 'wf-s1',
      })
    )

    expect(html).toContain('Webhook Secret / Token (required in production)')
    expect(html).toContain('Authorization: Bearer &lt;secret&gt;')
    expect(html).toContain('Authorization: Bearer test-secret-token-123')
  })
})
