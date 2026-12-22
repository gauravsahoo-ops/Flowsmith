import { describe, expect, it } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import SalesforceNodeEditor from './SalesforceNodeEditor'

describe('SalesforceNodeEditor updated_since', () => {
  it('renders the updated-since filter for Get Many queries', () => {
    const node = {
      id: 'salesforce_query_1',
      type: 'salesforce',
      parameters: {
        resource: 'Account',
        object_name: 'Account',
        operation: 'get_many',
        mode: 'soql',
        soql: 'SELECT Id, Name, LastModifiedDate FROM Account',
        updated_since: '10 minutes',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(SalesforceNodeEditor, {
        node,
        onParamsChange: () => {},
      }),
    )
    expect(html).toContain('Updated since (time period or timestamp)')
    expect(html).toContain('value="10 minutes"')
    expect(html).toContain('Leave empty to return all')
  })

  it('does not render the query filter for non-query operations', () => {
    const node = {
      id: 'salesforce_get_1',
      type: 'salesforce',
      parameters: {
        resource: 'Account',
        object_name: 'Account',
        operation: 'get',
        record_id: '001000000000001AAA',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(SalesforceNodeEditor, {
        node,
        onParamsChange: () => {},
      }),
    )
    expect(html).not.toContain('Updated since (time period or timestamp)')
  })
})
