import { describe, it, expect, vi } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import HubSpotOAuthModal from './HubSpotOAuthModal'

describe('HubSpotOAuthModal Component', () => {
  it('renders nothing when isOpen is false', () => {
    const html = renderToStaticMarkup(
      React.createElement(HubSpotOAuthModal, { isOpen: false, onClose: vi.fn() })
    )
    expect(html).toBe('')
  })

  it('renders Obsidian Glass modal with HubSpot branding and tabs when isOpen is true', () => {
    const html = renderToStaticMarkup(
      React.createElement(HubSpotOAuthModal, {
        isOpen: true,
        onClose: vi.fn(),
        initialData: {
          id: 'cred_hs_123',
          name: 'My HubSpot CRM',
          data: {
            client_id: 'hs_client_id_test',
            user: 'user@example.com',
            hub_id: '12345678',
          },
        },
      })
    )

    // Header & badges
    expect(html).toContain('Edit HubSpot Credential')
    expect(html).toContain('OAuth 2.0')
    expect(html).toContain('Connect with OAuth 2.0 or a HubSpot service key')

    // Tabs
    expect(html).toContain('OAuth App Credentials')
    expect(html).toContain('Service Key')
    expect(html).toContain('Setup Guide')

    // Active connection preview
    expect(html).toContain('user@example.com')
    expect(html).toContain('12345678')

    // Buttons
    expect(html).toContain('Save Configuration')
    expect(html).toContain('Connect with HubSpot')
    expect(html).toContain('Cancel')
  })

  it('renders the researched setup guide with OAuth and service-key steps', () => {
    const html = renderToStaticMarkup(
      React.createElement(HubSpotOAuthModal, {
        isOpen: true,
        onClose: vi.fn(),
        initialTab: 'guide',
      })
    )

    expect(html).toContain('Option A')
    expect(html).toContain('Option B')
    expect(html).toContain('crm.objects.contacts.read')
    expect(html).toContain('crm.objects.owners.read')
    expect(html).toContain('Development')
    expect(html).toContain('Keys')
    expect(html).toContain('Service keys')
    expect(html).toContain('pat-na1-')
    expect(html).toContain('account-service-keys')
    expect(html).toContain('/api/auth/hubspot/callback')
  })
})
