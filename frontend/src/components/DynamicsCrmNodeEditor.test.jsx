import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import DynamicsCrmNodeEditor from './DynamicsCrmNodeEditor'

describe('DynamicsCrmNodeEditor Suite', () => {
  it('renders resource and operation selection with Dataverse CRM defaults', () => {
    const node = {
      id: 'dynamics_1',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Contact',
        entity: 'contacts',
        operation: 'create',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Resource')
    expect(html).toContain('Table / Entity Set Name')
    expect(html).toContain('Operation')
    expect(html).toContain('Record Fields')
    expect(html).toContain('Advanced Options')
  })

  it('renders record ID field for update and get operations', () => {
    const node = {
      id: 'dynamics_2',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Account',
        entity: 'accounts',
        operation: 'update',
        record_id: '11111111-2222-3333-4444-555555555555',
        data: { name: 'Contoso Ltd' },
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Record ID (GUID)')
    expect(html).toContain('11111111-2222-3333-4444-555555555555')
    expect(html).toContain('Account Name')
  })

  it('renders alternate key inputs for upsert operation', () => {
    const node = {
      id: 'dynamics_3',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Contact',
        entity: 'contacts',
        operation: 'upsert',
        key_field: 'emailaddress1',
        key_value: 'alex@contoso.com',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Record ID (GUID)')
    expect(html).toContain('Alternate Key Field')
    expect(html).toContain('Alternate Key Value')
    expect(html).toContain('alex@contoso.com')
    expect(html).toContain('Leave empty to use an alternate key instead')
  })

  it('renders query parameters when operation is query', () => {
    const node = {
      id: 'dynamics_4',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Opportunity',
        entity: 'opportunities',
        operation: 'query',
        filter: "statecode eq 0",
        top: 25,
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Query Mode')
    expect(html).toContain('OData Filters')
    expect(html).toContain('FetchXML')
    expect(html).toContain('Filter Query ($filter)')
    expect(html).toContain('statecode eq 0')
  })

  it('renders action inputs when operation is execute_action', () => {
    const node = {
      id: 'dynamics_5',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Action',
        operation: 'execute_action',
        action_name: 'WhoAmI',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Action Name')
    expect(html).toContain('WhoAmI')
    expect(html).toContain('Action Parameters (JSON)')
  })

  it('preserves a dynamic record expression instead of replacing it with empty fields', () => {
    const node = {
      id: 'dynamics_6',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Account',
        entity: 'accounts',
        operation: 'create',
        data: '{{ $json.account_data }}',
        record: '{{ $json.account_data }}',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('data-testid="dyn-fields-expression-note"')
    expect(html).toContain('data-testid="dyn-replace-expression"')
    expect(html).toContain('Replace with fields')
    expect(html).not.toContain('No columns added yet.')
  })

  it('infers CustomTable for a non-standard entity even when a stale resource was saved', () => {
    const node = {
      id: 'dynamics_7',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Contact',
        entity: 'new_leadses',
        operation: 'query',
        select: 'contactid, firstname',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Specify any custom Dataverse table logical name')
    expect(html).not.toContain('Represents an individual person')
    expect(html).toContain('new_leadses')
  })

  it('renders helper operations as selectable instead of falling back to create', () => {
    for (const [operation, hint] of [
      ['whoami', 'Return the current Dataverse user'],
      ['list_tables', 'List Dataverse tables'],
      ['describe_entity', 'Return field metadata'],
    ]) {
      const node = {
        id: `dynamics_${operation}`,
        type: 'dynamics_crm',
        parameters: { resource: 'Contact', entity: 'contacts', operation },
      }
      const html = renderToStaticMarkup(
        React.createElement(DynamicsCrmNodeEditor, {
          node,
          onParamsChange: () => {},
        })
      )
      expect(html).toContain(hint)
      expect(html).not.toContain('Create a new record in Dataverse')
    }
  })

  it('recognizes the published fetchXml camelCase field as FetchXML mode', () => {
    const node = {
      id: 'dynamics_fetchxml',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Account',
        entity: 'accounts',
        operation: 'query',
        fetchXml: '<fetch><entity name="account"/></fetch>',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('FetchXML Query')
    expect(html).toContain('&lt;fetch&gt;')
  })

  it('renders pagination and resume controls for queries', () => {
    const node = {
      id: 'dynamics_paging',
      type: 'dynamics_crm',
      parameters: {
        resource: 'Account',
        entity: 'accounts',
        operation: 'query',
        page_size: 250,
        max_pages: 4,
        return_all: false,
        after: '{{ $json.next_link }}',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(DynamicsCrmNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Records per Request (page_size)')
    expect(html).toContain('Resume from nextLink (after)')
  })
})
