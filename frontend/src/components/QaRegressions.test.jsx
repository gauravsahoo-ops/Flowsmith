import { describe, it, expect, vi, beforeEach } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { MemoryRouter } from 'react-router-dom'
import ScheduleTriggerEditor from './ScheduleTriggerEditor'
import { NodeExecutionSettings } from './NodeEditorModal'
import AppSidebar from '../layout/AppSidebar'

let mockUser = { role: 'member', email: 'builder@example.com' }

vi.mock('../utils/userProfile', async () => {
  const actual = await vi.importActual('../utils/userProfile')
  return {
    ...actual,
    getDynamicUser: () => mockUser,
  }
})

describe('QA Audit Regression Suite', () => {
  beforeEach(() => {
    mockUser = { role: 'member', email: 'builder@example.com' }
  })

  it('ScheduleTriggerEditor renders a single Timezone dropdown in cron and interval modes', () => {
    const cronHtml = renderToStaticMarkup(
      React.createElement(ScheduleTriggerEditor, {
        node: {
          id: 'sched_1',
          type: 'schedule',
          parameters: {
            rules: [{ id: 'r1', interval: 'cron', cron: '*/5 * * * *', timezone: 'UTC', collapsed: false }],
          },
        },
        onParamsChange: () => {},
      }),
    )
    expect((cronHtml.match(/<span>Timezone/g) || []).length).toBe(1)
    expect(cronHtml).toContain('Asia/Kolkata')

    const intervalHtml = renderToStaticMarkup(
      React.createElement(ScheduleTriggerEditor, {
        node: {
          id: 'sched_2',
          type: 'schedule',
          parameters: {
            rules: [{ id: 'r2', interval: 'minutes', value: 15, timezone: 'Asia/Tokyo', collapsed: false }],
          },
        },
        onParamsChange: () => {},
      }),
    )
    expect((intervalHtml.match(/<span>Timezone/g) || []).length).toBe(1)
    expect(intervalHtml).toContain('Asia/Tokyo')
  })

  it('NodeEditorModal Settings tab surfaces engine settings and normalizes hyphenated non-idempotent hint', () => {
    const html = renderToStaticMarkup(
      React.createElement(NodeExecutionSettings, {
        node: {
          id: 'gmail_1',
          type: 'gmail',
          name: 'Send Gmail',
          parameters: {},
          settings: { retry_max_attempts: 2, retry_backoff_seconds: 2 },
        },
        meta: {
          type: 'gmail',
          display_name: 'Gmail',
          category: 'Email',
          idempotency: 'non-idempotent',
        },
        setSetting: () => {},
      }),
    )
    expect(html).toContain('Continue on error')
    expect(html).toContain('Timeout (seconds)')
    expect(html).toContain('This node is not idempotent')
    expect(html).not.toContain('Always Output Data')
    expect(html).not.toContain('Retry On Fail')
  })

  it('AppSidebar allows builder workspace navigation for self-registered member accounts while restricting tenant staff', () => {
    mockUser = { role: 'member', email: 'member@example.com' }
    const memberHtml = renderToStaticMarkup(
      React.createElement(
        MemoryRouter,
        null,
        React.createElement(AppSidebar, {
          collapsed: false,
          onToggle: () => {},
          isMobile: false,
          mobileOpen: false,
          onMobileClose: () => {},
          onLogout: () => {},
        }),
      ),
    )
    expect(memberHtml).toContain('Credentials')
    expect(memberHtml).toContain('Executions')
    expect(memberHtml).toContain('Data Tables')
    expect(memberHtml).toContain('AI Studio')
    expect(memberHtml).toContain('Templates')
    expect(memberHtml).toContain('Monitoring')
    expect(memberHtml).not.toContain('>Tenants<')
    expect(memberHtml).not.toContain('>Staff<')

    mockUser = { role: 'staff', email: 'staff@tenant.example.com', tenant: { id: 't1', short_code: 'ACME' } }
    const staffHtml = renderToStaticMarkup(
      React.createElement(
        MemoryRouter,
        null,
        React.createElement(AppSidebar, {
          collapsed: false,
          onToggle: () => {},
          isMobile: false,
          mobileOpen: false,
          onMobileClose: () => {},
          onLogout: () => {},
        }),
      ),
    )
    expect(staffHtml).toContain('Overview')
    expect(staffHtml).toContain('Workflows')
    expect(staffHtml).toContain('Integrations')
    expect(staffHtml).not.toContain('Credentials')
    expect(staffHtml).not.toContain('Executions')
    expect(staffHtml).not.toContain('AI Studio')
  })
})
