import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import DynamicNodeConfigPanel from './DynamicNodeConfigPanel'
import { buildOperationSearchOptions } from '../../utils/operationOptions'

describe('DynamicNodeConfigPanel Suite', () => {
  const mockNode = {
    id: 'node-1',
    type: 'mssql',
    parameters: {
      operation: 'query',
      query: 'SELECT * FROM Users',
    },
    credentials: {
      mssql: 'cred-123',
    },
    settings: {
      timeout_seconds: 30,
    },
  }

  const mockMeta = {
    display_name: 'Microsoft SQL Server',
    credential_types: ['mssql'],
    operations: {
      query: {
        display_name: 'Execute Query',
        description: 'Run SQL Query against MSSQL',
        idempotency: 'idempotent',
        retryable: true,
        properties: ['query', 'parameters'],
      },
      insert: {
        display_name: 'Insert Row',
        description: 'Insert new row into table',
        idempotency: 'non_idempotent',
        retryable: false,
        properties: ['table', 'data'],
      },
    },
    parameters_schema: {
      type: 'object',
      properties: {
        operation: {
          type: 'string',
          enum: ['query', 'insert'],
        },
        query: {
          type: 'string',
          title: 'SQL Query',
        },
        parameters: {
          type: 'array',
          title: 'Parameters',
        },
        table: {
          type: 'string',
          title: 'Table Name',
        },
        data: {
          type: 'object',
          title: 'Row Data',
        },
      },
    },
  }

  const mockCredentials = [
    {
      id: 'cred-123',
      name: 'Production MSSQL DB',
      type: 'mssql',
    },
  ]

  it('renders operation selector with correct active value and badges', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
      })
    )

    expect(html).toContain('Operation')
    expect(html).toContain('Execute Query')
    expect(html).toContain('Idempotent')
    expect(html).toContain('Auto-Retry')
  })

  it('shows query field for query op and filters unselected operation fields', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
      })
    )

    expect(html).toContain('SQL Query')
    expect(html).toContain('SELECT * FROM Users')
    // Table Name should not be rendered for query operation
    expect(html).not.toContain('Table Name')
  })

  it('renders credential picker with connected status', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
      })
    )

    expect(html).toContain('Credential')
    expect(html).toContain('Production MSSQL DB')
    expect(html).toContain('Connected')
  })

  it('renders advanced options accordion and step test button', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
        onExecuteStep: async () => {},
      })
    )

    expect(html).toContain('Advanced Options')
    expect(html).toContain('Test Step')
  })

  it('disables the step test button while another step run is in flight', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
        onExecuteStep: async () => {},
        executing: true,
      })
    )

    expect(html).toContain('Testing...')
    expect(html).toMatch(/class="dncp-test-btn"[^>]*disabled/)
  })

  it('renders output preview when last execution data exists', () => {
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: {
          ...mockNode,
          last_execution: {
            status: 'success',
            output: { count: 42, rows: [{ id: 1, name: 'Alice' }] },
          },
        },
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
      })
    )

    expect(html).toContain('Last Output Preview')
    expect(html).toContain('&quot;count&quot;: 42')
    expect(html).toContain('&quot;Alice&quot;')
  })

  it('never fabricates a preview result when no execution endpoint is connected', () => {
    // P0-4: the panel previously invented
    // { status: 'success', simulated: true, output: [{ status: 'verified' }] }
    // on click. It must not do so in any code path.
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        credentials: mockCredentials,
        // NOTE: no onExecuteStep prop on purpose
      })
    )

    expect(html).toContain('disabled')
    expect(html).not.toContain('simulated')
    expect(html).not.toContain('Step preview validated')
    expect(html).not.toContain('verified')
  })

  it('does not mutate node.settings during render', () => {
    // P0-1: the advanced section previously assigned node.settings.<key> in its
    // onChange, which bypasses the store. Render must never touch node.settings;
    // changes flow through onSettingsChange instead.
    const before = JSON.stringify(mockNode.settings)
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mockNode,
        meta: mockMeta,
        onParamsChange: () => {},
        onSettingsChange: () => {},
        credentials: mockCredentials,
      })
    )

    expect(html).toContain('Advanced Options')
    expect(html).toContain('Test Step')
    expect(JSON.stringify(mockNode.settings)).toBe(before)
    expect(mockNode.settings).toEqual({ timeout_seconds: 30 })
  })

  it('builds operation search aliases that match "HubSpot methods"', () => {
    const options = buildOperationSearchOptions(
      ['search', 'list_object_types'],
      {
        search: { display_name: 'Search Record', description: 'Find records by property value.' },
        list_object_types: { display_name: 'List Object Types', description: 'Discover custom objects.' },
      },
      'HubSpot',
    )
    const haystack = options.map((opt) => [
      opt.label,
      opt.description,
      ...(opt.aliases || []),
    ].join(' ').toLowerCase())

    expect(haystack.some((text) => text.includes('hubspot') && text.includes('methods'))).toBe(true)
  })

  it('shows only credentials whose type exactly matches the required connector credential type', () => {
    const hubspotMeta = {
      display_name: 'HubSpot',
      credential_types: ['hubspot'],
      operations: {
        update: {
          display_name: 'Update Record',
          description: 'Update a HubSpot record.',
          properties: [],
        },
      },
      parameters_schema: { type: 'object', properties: {} },
      fields: [],
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: {
          id: 'hs-creds',
          type: 'hubspot',
          parameters: { operation: 'update' },
          credentials: { hubspot: 'cred-hs' },
          settings: {},
        },
        meta: hubspotMeta,
        onParamsChange: () => {},
        credentials: [
          { id: 'cred-hs', name: 'HubSpot CRM account', type: 'hubspot' },
          { id: 'cred-hs-dev', name: 'HubSpot Developer App', type: 'hubspot_developer' },
        ],
      }),
    )

    expect(html).toContain('data-testid="dncp-credential-select-hubspot"')
    expect(html).toContain('HubSpot CRM account')
    expect(html).not.toContain('HubSpot Developer App')
    expect(html).not.toContain('dncp-credential-select-hubspot_developer')
  })

  it('renders HubSpot operation and object controls as searchable selects', () => {
    const hubspotMeta = {
      display_name: 'HubSpot',
      credential_types: ['hubspot'],
      operations: {
        search: {
          display_name: 'Search Record',
          description: 'Find records by property value.',
          properties: ['object_type', 'search_field', 'search_value'],
        },
      },
      parameters_schema: { type: 'object', properties: {} },
      fields: [
        { name: 'operation', title: 'Operation', type: 'select', required: true },
        { name: 'object_type', title: 'Object type', type: 'string', required: true, default: 'contacts' },
        { name: 'search_field', title: 'Search property', type: 'string' },
        { name: 'search_value', title: 'Search value', type: 'string' },
      ],
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: {
          id: 'hs-1',
          type: 'hubspot',
          parameters: { operation: 'search', object_type: 'contacts', search_field: 'email', search_value: 'a@b.com' },
          credentials: { hubspot: 'cred-hs' },
          settings: {},
        },
        meta: hubspotMeta,
        onParamsChange: () => {},
        credentials: [{ id: 'cred-hs', name: 'HubSpot account', type: 'hubspot' }],
      })
    )

    expect(html).toContain('searchable-select')
    expect(html).toContain('Search Record')
    expect(html).toContain('data-testid="dncp-select-object_type"')
    expect(html).not.toContain('id="dncp-op-select"')
  })

  it('renders inline HubSpot Fields for create/update instead of the modal mapper', () => {
    const hubspotMeta = {
      display_name: 'HubSpot',
      credential_types: ['hubspot'],
      operations: {
        create: {
          display_name: 'Create Record',
          description: 'Create a HubSpot record.',
          properties: ['object_type', 'properties'],
          required: ['object_type', 'properties'],
        },
      },
      parameters_schema: { type: 'object', properties: {} },
      fields: [
        { name: 'operation', title: 'Operation', type: 'select', required: true },
        { name: 'object_type', title: 'Object type', type: 'string', required: true, default: 'contacts' },
        { name: 'properties', title: 'Properties', type: 'json', group: 'parameters', required: true },
      ],
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: {
          id: 'hs-2',
          type: 'hubspot',
          parameters: {
            operation: 'create',
            object_type: 'contacts',
            properties: { email: '{{ $json.email }}' },
          },
          credentials: { hubspot: 'cred-hs' },
          settings: {},
        },
        meta: hubspotMeta,
        onParamsChange: () => {},
        credentials: [{ id: 'cred-hs', name: 'HubSpot account', type: 'hubspot' }],
      }),
    )

    expect(html).toContain('data-testid="hs-fields-editor"')
    expect(html).toContain('Fields')
    expect(html).toContain('+ Add Field')
    expect(html).toContain('data-testid="hs-field-email"')
    expect(html).not.toContain('Revenue field mapper')
    expect(html).not.toContain('Map fields')
  })

  it('renders HubSpot list property_names as a multi-value picker', () => {
    const hubspotMeta = {
      display_name: 'HubSpot',
      credential_types: ['hubspot'],
      operations: {
        list: {
          display_name: 'List Records',
          description: 'List HubSpot records.',
          properties: ['object_type', 'property_names'],
          required: ['object_type'],
        },
      },
      parameters_schema: { type: 'object', properties: {} },
      fields: [
        { name: 'operation', title: 'Operation', type: 'select', required: true },
        { name: 'object_type', title: 'Object type', type: 'string', required: true, default: 'contacts' },
        {
          name: 'property_names',
          title: 'Properties to return',
          type: 'list',
          group: 'parameters',
          options_source: { placeholder: 'Search HubSpot properties', searchable: true },
        },
      ],
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: {
          id: 'hs-3',
          type: 'hubspot',
          parameters: {
            operation: 'list',
            object_type: 'contacts',
            property_names: ['email', 'firstname'],
          },
          credentials: { hubspot: 'cred-hs' },
          settings: {},
        },
        meta: hubspotMeta,
        onParamsChange: () => {},
        credentials: [{ id: 'cred-hs', name: 'HubSpot account', type: 'hubspot' }],
      }),
    )

    expect(html).toContain('data-testid="dncp-multi-property_names"')
    expect(html).toContain('data-testid="multi-value-select"')
    expect(html).toContain('email')
    expect(html).toContain('firstname')
    expect(html).toContain('aria-label="Remove email"')
  })

  it('renders the GA4 report builder instead of raw GA4 transport envelopes', () => {
    const gaMeta = {
      display_name: 'Google Analytics',
      credential_types: ['google_analytics'],
      operations: {
        run_report: {
          display_name: 'Run Report',
          description: 'Run a GA4 report.',
          properties: [
            'property_id',
            'date_range',
            'metrics',
            'dimensions',
          ],
          required: ['property_id'],
        },
        run_realtime_report: {
          display_name: 'Run Realtime Report',
          description: 'Run a GA4 realtime report.',
          properties: ['property_id', 'metrics', 'dimensions'],
          required: ['property_id'],
        },
      },
      parameters_schema: { type: 'object', properties: {} },
      fields: [
        { name: 'operation', title: 'Operation', type: 'select', required: true },
        {
          name: 'property_id',
          title: 'GA4 Property',
          type: 'string',
          required: true,
          options_source: {
            placeholder: 'Search GA4 properties',
            searchable: true,
            allow_custom: true,
          },
        },
        {
          name: 'date_range',
          title: 'Date range',
          type: 'select',
          show_if: { operation: ['run_report'] },
        },
        {
          name: 'metrics',
          title: 'Metrics',
          type: 'list',
          options_source: { depends_on: ['property_id'], searchable: true },
          show_if: { operation: ['run_report', 'run_realtime_report'] },
        },
        {
          name: 'dimensions',
          title: 'Dimensions',
          type: 'list',
          options_source: { depends_on: ['property_id'], searchable: true },
          show_if: { operation: ['run_report', 'run_realtime_report'] },
        },
      ],
    }
    const gaNode = {
      id: 'ga-1',
      type: 'google_analytics',
      parameters: {
        operation: 'run_report',
        property_id: '571143877',
        date_range: 'last_7_days',
        metrics: ['activeUsers'],
        dimensions: ['date'],
      },
      credentials: { google_analytics: 'cred-ga' },
      settings: {},
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: gaNode,
        meta: gaMeta,
        onParamsChange: () => {},
        credentials: [{ id: 'cred-ga', name: 'Google Analytics OAuth', type: 'google_analytics' }],
      }),
    )

    expect(html).toContain('data-testid="dncp-field-property_id"')
    expect(html).toContain('data-testid="ga4-report-builder"')
    expect(html).toContain('GA4 report builder')
    expect(html).toContain('571143877')
    // Builder fields are rendered by the guided component, not duplicated as raw inputs.
    expect(html).not.toContain('data-testid="dncp-field-date_range"')
    expect(html).not.toContain('data-testid="dncp-field-metrics"')
  })

  it('renders the Mailchimp merge-field editor instead of a raw object textarea', () => {
    const mailchimpMeta = {
      display_name: 'Mailchimp',
      credential_types: ['mailchimp'],
      operations: {
        add_member: {
          display_name: 'Add Contact',
          description: 'Add a contact to an audience with optional merge fields.',
          properties: ['list_id', 'email', 'status', 'merge_fields'],
          required: ['list_id', 'email'],
        },
      },
      parameters_schema: {
        type: 'object',
        properties: {
          operation: { type: 'string', enum: ['add_member'] },
          list_id: { type: 'string', title: 'Audience id' },
          email: { type: 'string', title: 'Email address' },
          status: { type: 'string', title: 'Status' },
          merge_fields: { type: 'object', title: 'Merge fields' },
        },
        required: ['list_id', 'email'],
      },
    }
    const mailchimpNode = {
      id: 'mc-1',
      type: 'mailchimp',
      parameters: {
        operation: 'add_member',
        list_id: 'AUD1',
        email: 'ada@example.com',
        status: 'subscribed',
        merge_fields: {
          FNAME: 'Ada',
          LNAME: 'Lovelace',
          ADDRESS: { addr1: '1 Main St', city: 'London' },
        },
      },
      credentials: { mailchimp: 'cred-mc' },
      settings: {},
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicNodeConfigPanel, {
        node: mailchimpNode,
        meta: mailchimpMeta,
        onParamsChange: () => {},
        credentials: [{ id: 'cred-mc', name: 'Mailchimp Prod', type: 'mailchimp' }],
      }),
    )

    expect(html).toContain('data-testid="dncp-field-merge_fields"')
    expect(html).toContain('data-testid="mc-fields-editor"')
    expect(html).toContain('data-testid="mc-field-FNAME"')
    expect(html).toContain('Custom Field 1')
    expect(html).toContain('Ada')
    expect(html).toContain('Raw JSON / expression')
  })
})
