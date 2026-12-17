import React from 'react'
import './HubSpotOAuthModal.css'

export const HUBSPOT_CORE_SCOPES = [
  'oauth',
  'crm.objects.contacts.read',
  'crm.objects.contacts.write',
  'crm.objects.companies.read',
  'crm.objects.companies.write',
  'crm.objects.deals.read',
  'crm.objects.deals.write',
  'crm.objects.tickets.read',
  'crm.objects.tickets.write',
  'crm.objects.products.read',
  'crm.objects.products.write',
  'crm.objects.owners.read',
  'crm.lists.read',
  'crm.lists.write',
  'crm.schemas.contacts.read',
  'crm.schemas.companies.read',
  'crm.schemas.deals.read',
]

export const HUBSPOT_OPTIONAL_SCOPES = [
  'crm.objects.custom.read',
  'crm.objects.custom.write',
  'crm.schemas.custom.read',
  'crm.objects.quotes.read',
  'crm.objects.quotes.write',
  'crm.schemas.quotes.read',
]

export function ScopeTags({ scopes }) {
  return (
    <div className="hs-scope-tags">
      {scopes.map((scope) => (
        <span key={scope} className="hs-scope-tag">{scope}</span>
      ))}
    </div>
  )
}

export default function HubSpotSetupGuide({ redirectUrl = '' }) {
  return (
    <div className="hs-guide-wrap">
      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">i</span>
          <span className="hs-step-title">Choose one connection method</span>
        </div>
        <p className="hs-step-body">
          Use <strong>OAuth 2.0</strong> for production and multi-portal installs. Use a{' '}
          <strong>service key</strong> (also shown as a private app token) for a single portal
          or a quick test. Both are sent to HubSpot as a Bearer token; Flowsmith encrypts the
          stored value at rest.
        </p>
      </div>

      <h4 style={{ margin: '4px 0 0', fontSize: 13 }}>Option A — OAuth 2.0 (recommended)</h4>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">1</span>
          <span className="hs-step-title">Create a HubSpot app</span>
        </div>
        <p className="hs-step-body">
          Sign in to your HubSpot developer account and create an app (or a project containing
          an app) at{' '}
          <a href="https://developers.hubspot.com" target="_blank" rel="noopener noreferrer" style={{ color: '#ff7a59' }}>
            developers.hubspot.com
          </a>
          . Open the app and select the <strong>Auth</strong> tab. You need Super Admin or
          Marketplace access permission to install the app.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">2</span>
          <span className="hs-step-title">Add the exact Redirect URL</span>
        </div>
        <p className="hs-step-body">
          Paste this URL into the app&apos;s <strong>Redirect URLs</strong>. HubSpot requires an
          exact match; production URLs must use <code>https</code>. Plain <code>http</code> is
          only accepted for <code>localhost</code> development, and IP addresses are not
          supported.
          <br />
          <code style={{ background: 'rgba(0,0,0,0.3)', padding: '2px 6px', borderRadius: 4, display: 'inline-block', marginTop: 6, color: '#ff7a59', wordBreak: 'break-all' }}>
            {redirectUrl || 'https://your-flowsmith-host/api/auth/hubspot/callback'}
          </code>
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">3</span>
          <span className="hs-step-title">Select the scopes Flowsmith requests</span>
        </div>
        <p className="hs-step-body">
          Add these required scopes so contacts, companies, deals, tickets, owners, properties,
          associations, and pagination work:
        </p>
        <div style={{ paddingLeft: 32 }}>
          <ScopeTags scopes={HUBSPOT_CORE_SCOPES} />
        </div>
        <p className="hs-step-body" style={{ marginTop: 8 }}>
          Optional (only when you use these features): custom objects require an Enterprise
          portal; quotes require the matching HubSpot subscription. Add the optional scopes to
          both the HubSpot app and <code>HUBSPOT_SCOPES</code>; non-Enterprise portals will
          reject a required custom-object scope.
        </p>
        <div style={{ paddingLeft: 32 }}>
          <ScopeTags scopes={HUBSPOT_OPTIONAL_SCOPES} />
        </div>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">4</span>
          <span className="hs-step-title">Copy the app credentials and connect</span>
        </div>
        <p className="hs-step-body">
          Copy the <strong>Client ID</strong> (App ID) and <strong>Client Secret</strong> from
          the app&apos;s Auth tab into the OAuth tab, then click{' '}
          <strong>Connect with HubSpot</strong>. Flowsmith redirects to HubSpot, stores the
          refresh token encrypted, and refreshes access tokens automatically.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">5</span>
          <span className="hs-step-title">Verify the connection</span>
        </div>
        <p className="hs-step-body">
          After consent, Flowsmith calls <code>GET /crm/v3/objects/contacts?limit=1</code> to
          verify access. If you later add scopes, reconnect the credential so HubSpot issues a
          token with the new permissions.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">6</span>
          <span className="hs-step-title">Official HubSpot references</span>
        </div>
        <p className="hs-step-body">
          <a href="https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/oauth/working-with-oauth" target="_blank" rel="noopener noreferrer" style={{ color: '#ff7a59' }}>OAuth setup</a>
          {' · '}
          <a href="https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/scopes" target="_blank" rel="noopener noreferrer" style={{ color: '#ff7a59' }}>Scope reference</a>
          {' · '}
          <a href="https://developers.hubspot.com/docs/apps/developer-platform/build-apps/create-an-app" target="_blank" rel="noopener noreferrer" style={{ color: '#ff7a59' }}>Create an app</a>
        </p>
      </div>

      <h4 style={{ margin: '12px 0 0', fontSize: 13 }}>Option B — Service key / private app token</h4>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">1</span>
          <span className="hs-step-title">Create a service key in HubSpot</span>
        </div>
        <p className="hs-step-body">
          In HubSpot, go to <strong>Development &gt; Keys &gt; Service keys</strong> and click{' '}
          <strong>Create service key</strong>. Enter a name and click <strong>Add new scope</strong>.
          Service keys require Super Admin or the Developer tools access permission.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">2</span>
          <span className="hs-step-title">Add the same scopes</span>
        </div>
        <p className="hs-step-body">
          Select the required scopes listed above. Service keys are limited to REST API requests;
          they cannot authenticate webhooks, UI extensions, or other developer-platform features.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">3</span>
          <span className="hs-step-title">Copy the key and paste it into Flowsmith</span>
        </div>
        <p className="hs-step-body">
          On the key details page, click <strong>Show</strong> and then <strong>Copy</strong>. Paste
          the token into the Service Key tab and save. The token normally starts with{' '}
          <code>pat-na1-</code> (North America) or <code>pat-eu1-</code> (Europe).
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">4</span>
          <span className="hs-step-title">Rotate and protect the key</span>
        </div>
        <p className="hs-step-body">
          A HubSpot account can have at most 100 combined project apps, service keys, and MCP
          connectors. Turn on automatic rotation (3, 6, or 12 months) where possible. If a key
          is rotated or revoked, update the Flowsmith credential immediately.
        </p>
      </div>

      <div className="hs-step-card">
        <div className="hs-step-header">
          <span className="hs-step-num">!</span>
          <span className="hs-step-title">Troubleshooting</span>
        </div>
        <p className="hs-step-body">
          <strong>Redirect URI mismatch:</strong> the app value must exactly equal the callback URL above.
          {' '}<strong>Missing permissions / 403:</strong> add the scope in HubSpot, save the app, then reconnect.
          {' '}<strong>401 or revoked token:</strong> copy the current key again or rotate it.
          {' '}<strong>Custom objects fail:</strong> custom-object scopes are Enterprise-only; use a standard object instead.
        </p>
        <p className="hs-step-body">
          Official service-key guide:{' '}
          <a href="https://developers.hubspot.com/docs/apps/developer-platform/build-apps/authentication/account-service-keys" target="_blank" rel="noopener noreferrer" style={{ color: '#ff7a59' }}>
            Make API requests using a service key
          </a>
        </p>
      </div>
    </div>
  )
}
