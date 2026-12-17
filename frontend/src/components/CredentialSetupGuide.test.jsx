import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import CredentialSetupGuide from './CredentialSetupGuide'

const slackType = {
  type: 'slack',
  name: 'Slack',
  auth_method: 'Bearer Token',
  parameters_schema: {
    type: 'object',
    required: ['token'],
    properties: {
      token: { type: 'string', title: 'Bot Token', description: 'Slack bot OAuth token.' },
    },
  },
}

const postgresType = {
  type: 'postgres',
  name: 'PostgreSQL',
  auth_method: 'Database',
  parameters_schema: {
    type: 'object',
    required: ['dsn'],
    properties: {
      dsn: { type: 'string', title: 'DSN', description: 'PostgreSQL connection string.' },
    },
  },
}

describe('CredentialSetupGuide', () => {
  it('renders a provider checklist with official docs and required fields', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, { credentialType: slackType })
    )
    expect(html).toContain('Setup guide: Slack')
    expect(html).toContain('Setup checklist')
    expect(html).toContain('Create an API key or access token')
    expect(html).toContain('Required fields')
    expect(html).toContain('Bot Token')
    expect(html).toContain('https://api.slack.com/apps')
  })

  it('renders database-specific guidance', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, { credentialType: postgresType })
    )
    expect(html).toContain('least-privilege database user')
    expect(html).toContain('PostgreSQL connection string')
    expect(html).toContain('https://www.postgresql.org/docs/current/libpq-connect.html')
  })

  it('renders service-account steps for Firebase credentials', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'google_firebase_cloud_firestore',
          name: 'Google Cloud Firestore Service Account',
          auth_method: 'OAuth 2.0',
          parameters_schema: {
            type: 'object',
            required: ['project_id', 'client_email', 'private_key', 'token_uri'],
            properties: {
              project_id: { type: 'string', title: 'Project ID' },
              client_email: { type: 'string', title: 'Client Email' },
              private_key: { type: 'string', title: 'Private Key' },
              token_uri: { type: 'string', title: 'Token URI' },
            },
          },
        },
      })
    )
    expect(html).toContain('Create a service account')
    expect(html).toContain('private_key')
    expect(html).toContain('https://firebase.google.com/docs/firestore/quickstart')
  })

  it('renders API-key guidance for Google Translate', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'google_translate',
          name: 'Google Translate',
          auth_method: 'API Key',
          parameters_schema: {
            type: 'object',
            required: ['api_key'],
            properties: { api_key: { type: 'string', title: 'API Key' } },
          },
        },
      })
    )
    expect(html).toContain('Create an API key or access token')
    expect(html).toContain('https://cloud.google.com/translate/docs/setup')
  })

  it('renders Meta Lead Ads Page-token guidance', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'meta_ads',
          name: 'Meta Lead Ads Credentials',
          auth_method: 'OAuth 2.0',
          parameters_schema: {
            type: 'object',
            properties: {
              access_token: { type: 'string', title: 'Access Token' },
            },
          },
        },
      })
    )
    expect(html).toContain('Page access token')
    expect(html).toContain('static_token=true')
    expect(html).toContain('Lead Ads Testing Tool')
    expect(html).toContain('https://developers.facebook.com/docs/marketing-api/guides/lead-ads/')
  })

  it('renders WordPress application-password guidance', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'wordpress',
          name: 'WordPress Credentials',
          auth_method: 'API Key',
          parameters_schema: {
            type: 'object',
            properties: {
              username: { type: 'string', title: 'Username' },
              password: { type: 'string', title: 'Password' },
            },
          },
        },
      })
    )
    expect(html).toContain('Application Password')
    expect(html).toContain('self-hosted')
    expect(html).toContain('https://developer.wordpress.org/rest-api/using-the-rest-api/authentication/')
  })

  it('renders LinkedIn Ads partner-approval guidance', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'linkedin_ads',
          name: 'LinkedIn Ads Credentials',
          auth_method: 'OAuth 2.0',
          parameters_schema: {
            type: 'object',
            properties: {
              access_token: { type: 'string', title: 'Access Token' },
            },
          },
        },
      })
    )
    expect(html).toContain('Marketing Developer Platform')
    expect(html).toContain('r_marketing_leadgen_automation')
    expect(html).toContain('https://learn.microsoft.com/en-us/linkedin/marketing/')
  })

  it('uses declarative UI metadata for flow, scopes, and docs', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'meta_ads',
          name: 'Meta Lead Ads Credentials',
          auth_method: 'OAuth 2.0',
          parameters_schema: { type: 'object', properties: {} },
          ui: {
            flow_label: 'Page Token',
            docs_url: 'https://example.test/meta-docs',
            scopes: ['leads_retrieval', 'pages_show_list'],
          },
        },
      })
    )
    expect(html).toContain('Page Token')
    expect(html).toContain('leads_retrieval')
    expect(html).toContain('https://example.test/meta-docs')
  })

  it('renders service-account guidance for Google Sheets', () => {
    const html = renderToStaticMarkup(
      React.createElement(CredentialSetupGuide, {
        credentialType: {
          type: 'google_sheets',
          name: 'Google Sheets',
          auth_method: 'OAuth 2.0 or Service Account',
          parameters_schema: { type: 'object', properties: {} },
        },
      })
    )
    expect(html).toContain('Service Account JSON')
    expect(html).toContain('paste the spreadsheet ID')
    expect(html).toContain('https://console.cloud.google.com/apis/credentials')
  })

  it('renders nothing without a selected credential type', () => {
    expect(renderToStaticMarkup(React.createElement(CredentialSetupGuide, { credentialType: null }))).toBe('')
  })
})
