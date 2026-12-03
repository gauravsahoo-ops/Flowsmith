import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import HubSpotSetupGuide from './HubSpotSetupGuide'

describe('HubSpotSetupGuide', () => {
  it('renders valid OAuth and service-key setup steps', () => {
    const html = renderToStaticMarkup(
      React.createElement(HubSpotSetupGuide, {
        redirectUrl: 'https://flowsmith.example.com/api/auth/hubspot/callback',
      })
    )

    expect(html).toContain('Option A')
    expect(html).toContain('Option B')
    expect(html).toContain('https://flowsmith.example.com/api/auth/hubspot/callback')
    expect(html).toContain('Redirect URLs')
    expect(html).toContain('crm.objects.contacts.read')
    expect(html).toContain('crm.objects.companies.read')
    expect(html).toContain('crm.objects.deals.read')
    expect(html).toContain('crm.objects.tickets.read')
    expect(html).toContain('crm.objects.products.read')
    expect(html).toContain('crm.objects.owners.read')
    expect(html).toContain('crm.schemas.contacts.read')
    expect(html).toContain('crm.objects.custom.read')
    expect(html).toContain('Development')
    expect(html).toContain('Service keys')
    expect(html).toContain('pat-na1-')
    expect(html).toContain('pat-eu1-')
    expect(html).toContain('account-service-keys')
    expect(html).toContain('working-with-oauth')
    expect(html).toContain('authentication/scopes')
  })
})
