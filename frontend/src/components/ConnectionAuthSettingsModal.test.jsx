import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import ConnectionAuthSettingsModal from './ConnectionAuthSettingsModal'

const credential = { id: 'cred_1', name: 'Shared SMTP', type: 'smtp', credential_mode: 'private_token' }

describe('ConnectionAuthSettingsModal sharing permissions', () => {
  it('is read-only for use-only shared credentials', () => {
    const html = renderToStaticMarkup(
      React.createElement(ConnectionAuthSettingsModal, {
        isOpen: true,
        onClose: vi.fn(),
        credential,
        canManage: false,
      })
    )
    expect(html).toContain('use-only access')
    expect(html).toContain('Test Connection')
    expect(html).not.toContain('Save Settings')
    expect(html).not.toContain('Force Recover Token')
    expect(html).toContain('disabled')
  })

  it('allows management actions for managers', () => {
    const html = renderToStaticMarkup(
      React.createElement(ConnectionAuthSettingsModal, {
        isOpen: true,
        onClose: vi.fn(),
        credential,
        canManage: true,
      })
    )
    expect(html).not.toContain('use-only access')
    expect(html).toContain('Save Settings')
    expect(html).toContain('Force Recover Token')
  })
})
