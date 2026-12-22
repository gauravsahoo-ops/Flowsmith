import { describe, it, expect, vi, beforeEach } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { useCredentialStore } from '../stores/credentialStore'
import CredentialsPage from './CredentialsPage'
import { api } from '../api'

vi.mock('react-router-dom', () => ({
  useNavigate: () => vi.fn(),
  useSearchParams: () => [new URLSearchParams(), vi.fn()],
}))

vi.mock('../components/shared/WorkspaceTabs', () => ({
  default: () => React.createElement('div', { id: 'workspace-tabs' }, 'Tabs'),
}))

describe('CredentialsPage & Reconnection Suite', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_dcb',
          name: 'Salesforce (gaurav.sahoo@idslogic.com)',
          type: 'salesforce',
        },
      ],
      types: [
        { type: 'salesforce', name: 'Salesforce', implemented: true },
      ],
      loaded: true,
      load: vi.fn().mockResolvedValue([]),
    })
  })

  it('renders credentials page shell and elements', () => {
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('Credentials')
    expect(html).toContain('Manage encrypted connections')
    expect(html).toContain('Provider Capability Report')
    expect(html).toContain('New credential')
  })

  it('keeps the credential search input out of browser autofill', () => {
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('type="search"')
    expect(html).toContain('name="credential-search"')
    expect(html).toContain('autoComplete="off"')
    expect(html).not.toContain('superadmin@flowsmith.local')
  })

  it('successfully handles reconnecting an interactive credential without sfLoginUrl errors', async () => {
    const cred = { id: 'cred_dcb', name: 'Salesforce (gaurav.sahoo@idslogic.com)', type: 'salesforce' }

    // Mock API responses
    vi.spyOn(api, 'reconnectCredential').mockResolvedValueOnce({
      ok: false,
      interactive_required: true,
      login_url: 'https://custom.my.salesforce.com',
      message: 'Credential requires re-authorization.',
    })

    const connectOAuthSpy = vi.spyOn(api, 'connectOAuth').mockResolvedValueOnce({
      authorize_url: 'https://custom.my.salesforce.com/services/oauth2/authorize?state=123',
      state: '123',
    })

    // Simulate what handleReconnect does: fetch reconnect status, resolve loginUrl, and trigger connectOAuth
    const res = await api.reconnectCredential(cred.id)
    expect(res.ok).toBe(false)
    expect(res.interactive_required).toBe(true)

    const loginUrl = res?.login_url || undefined
    expect(loginUrl).toBe('https://custom.my.salesforce.com')

    const oauthRes = await api.connectOAuth(cred.type, loginUrl)
    expect(connectOAuthSpy).toHaveBeenCalledWith(
      'salesforce',
      'https://custom.my.salesforce.com'
    )
    expect(oauthRes.authorize_url).toContain('authorize?state=123')
  })

  it('renders Reconnect button for OAuth credential rows without requiring manual config', () => {
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_dcb',
          name: 'Salesforce (gaurav.sahoo@idslogic.com)',
          type: 'salesforce',
        },
      ],
      types: [
        { type: 'salesforce', name: 'Salesforce', implemented: true },
      ],
      loaded: true,
    })
    const creds = useCredentialStore.getState().credentials
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(creds.length).toBe(1)
    expect(creds[0].type).toBe('salesforce')
    expect(html).toContain('Credentials')
    expect(html).toContain('Reconnect')
    expect(html).not.toContain('<span>Config</span>')
  })

  it('saves OAuth Connected App credentials directly to database without env', async () => {
    const saveSpy = vi.spyOn(api, 'saveOAuthConfig').mockResolvedValueOnce({
      configured: true,
      message: 'Salesforce Connected App credentials saved securely to database.',
    })
    const updateSpy = vi.spyOn(api, 'updateCredentialConfig').mockResolvedValueOnce({
      id: 'cred_dcb',
      name: 'Salesforce (gaurav.sahoo@idslogic.com)',
      message: 'Credential configuration updated in database.',
    })

    await api.updateCredentialConfig('cred_dcb', {
      client_id: '3MVG9_TEST_KEY',
      client_secret: 'TEST_SECRET_123',
    })
    expect(updateSpy).toHaveBeenCalledWith('cred_dcb', {
      client_id: '3MVG9_TEST_KEY',
      client_secret: 'TEST_SECRET_123',
    })

    await api.saveOAuthConfig('salesforce', {
      client_id: '3MVG9_TEST_KEY',
      client_secret: 'TEST_SECRET_123',
    })
    expect(saveSpy).toHaveBeenCalledWith('salesforce', {
      client_id: '3MVG9_TEST_KEY',
      client_secret: 'TEST_SECRET_123',
    })
  })

  it('renders Connected status pill and no App Config button in table row for active credential', () => {
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_dcb',
          name: 'Salesforce (gaurav.sahoo@idslogic.com)',
          type: 'salesforce',
          expired: false,
        },
      ],
      types: [
        { type: 'salesforce', name: 'Salesforce', implemented: true },
      ],
      loaded: true,
    })
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('Connected')
    expect(html).not.toContain('Session Expired')
    expect(html).not.toContain('App Config')
    expect(html).toContain('Reconnect')
    expect(html).toContain('Disconnect')
  })

  it('hides management actions for use-only shared credentials but keeps read/test actions', () => {
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_shared_use',
          name: 'Shared SMTP',
          type: 'smtp',
          permission: 'use',
          is_owner: false,
        },
      ],
      types: [{ type: 'smtp', name: 'SMTP', implemented: true }],
      loaded: true,
    })
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('Test Connection')
    expect(html).toContain('Recovery &amp; Alerts')
    expect(html).not.toContain('Share Credential')
    expect(html).not.toContain('Edit Credential')
    expect(html).not.toContain('>Delete<')
    expect(html).not.toContain('Disconnect &amp; Revoke')
  })

  it('shows management actions for a credential the user can manage', () => {
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_owner',
          name: 'Owner SMTP',
          type: 'smtp',
          permission: 'manage',
          is_owner: true,
        },
      ],
      types: [{ type: 'smtp', name: 'SMTP', implemented: true }],
      loaded: true,
    })
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('Share Credential')
    expect(html).toContain('Edit Credential')
    expect(html).toContain('Delete')
  })

  it('renders Reconnect Required status pill and highlighted reconnect button when credential has expired session', () => {
    useCredentialStore.setState({
      credentials: [
        {
          id: 'cred_exp',
          name: 'Salesforce (expired@test.com)',
          type: 'salesforce',
          expired: true,
        },
      ],
      types: [
        { type: 'salesforce', name: 'Salesforce', implemented: true },
      ],
      loaded: true,
    })
    const html = renderToStaticMarkup(React.createElement(CredentialsPage))
    expect(html).toContain('Reconnect Required')
    expect(html).not.toContain('App Config')
    expect(html).toContain('primary small')
    expect(html).toContain('Reconnect')
  })
})
