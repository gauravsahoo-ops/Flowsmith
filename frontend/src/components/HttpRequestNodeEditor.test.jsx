import { describe, it, expect } from 'vitest'
import React from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import HttpRequestNodeEditor, { detectUpstreamTokenPath } from './HttpRequestNodeEditor'

describe('HttpRequestNodeEditor Suite', () => {
  it('renders direct authorization and authentication options', () => {
    const node = {
      id: 'http_1',
      type: 'http_request',
      parameters: {
        method: 'GET',
        url: 'https://api.example.com/test',
        authentication: 'none',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Bearer Token (Direct Authorization Header)')
    expect(html).toContain('Custom Header / API Key (Authorization)')
    expect(html).toContain('Basic Auth (Direct)')
    expect(html).toContain('Predefined Credential Type (Saved)')
    expect(html).toContain('Generic Credential Type (Saved)')
  })

  it('renders direct Bearer Token card when auth_type is bearer', () => {
    const node = {
      id: 'http_2',
      type: 'http_request',
      parameters: {
        method: 'POST',
        url: 'https://api.example.com/data',
        authentication: 'generic',
        auth_type: 'bearer',
        auth_token: 'secret_jwt_token',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Sends direct header:')
    expect(html).toContain('Authorization: Bearer &lt;token&gt;')
    expect(html).toContain('Bearer Token')
    expect(html).toContain('secret_jwt_token')
  })

  it('renders Quick Add header presets and header datalist', () => {
    const node = {
      id: 'http_3',
      type: 'http_request',
      parameters: {
        method: 'GET',
        url: 'https://api.example.com/data',
        sendHeaders: true,
        headerParameters: [
          { name: 'Authorization', value: 'Bearer token_123' },
        ],
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('+ Authorization Header')
    expect(html).toContain('+ Content-Type: JSON')
    expect(html).toContain('+ Accept: JSON')
    expect(html).toContain('id="fs-header-datalist"')
    expect(html).toContain('value="Authorization"')
    expect(html).toContain('Auth')
    expect(html).toContain('Key-Value Headers')
  })

  it('renders segmented control for query parameters and headers', () => {
    const node = {
      id: 'http_4',
      type: 'http_request',
      parameters: {
        method: 'GET',
        url: 'https://api.example.com/data',
        sendQuery: true,
        sendHeaders: true,
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Key-Value Parameters')
    expect(html).toContain('Query JSON / Expression')
    expect(html).toContain('Key-Value Headers')
    expect(html).toContain('Headers JSON / Expression')
  })

  it('renders upstream token detection banner when token exists in mapping or inputData', () => {
    const node = {
      id: 'http_5',
      type: 'http_request',
      parameters: {
        method: 'GET',
        url: 'https://api.example.com/protected',
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
        inputData: { access_token: 'test_token_123' },
      })
    )
    expect(html).toContain('Upstream Token Detected')
    expect(html).toContain('Use as Bearer Token')
  })

  it('detects tokens only from the direct upstream node when upstreamNodeId is known', () => {
    const mapping = [
      { node_id: 'login', path: 'body.access_token', type: 'str' },
      { node_id: 'login', path: 'access_token', type: 'str' },
    ]
    // Direct upstream is the Login node -> prefer top-level access_token.
    expect(detectUpstreamTokenPath(mapping, null, 'login')).toBe('access_token')
    // Direct upstream is a loop/code node -> earlier Login token is NOT reachable via $json.
    expect(detectUpstreamTokenPath(mapping, null, 'code_2')).toBeNull()
  })

  it('falls back to nested body token in actual input data', () => {
    expect(
      detectUpstreamTokenPath([], [{ json: { body: { access_token: 'tok' } } }], 'loop')
    ).toBe('body.access_token')
  })

  it('hides the token banner when the token belongs to a non-direct upstream node', () => {
    const node = {
      id: 'http_loop_1',
      type: 'http_request',
      parameters: { method: 'GET', url: 'https://api.example.com/items' },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
        upstreamNodeId: 'code_2',
        mapping: [{ node_id: 'login', path: 'body.access_token', type: 'str' }],
      })
    )
    expect(html).not.toContain('Upstream Token Detected')
    expect(html).not.toContain('Use as Bearer Token')
  })

  it('renders the raw JSON body editor fields for Send Body', () => {
    const node = {
      id: 'http_7',
      type: 'http_request',
      parameters: {
        method: 'POST',
        url: 'https://api.example.com/products',
        sendBody: true,
        bodyContentType: 'json',
        jsonBodyMode: 'raw',
        rawBody: "{{ $json['emmas_diary_payload'] }}",
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Send Body')
    expect(html).toContain('Body Content Type')
    expect(html).toContain('Specify Body')
    expect(html).toContain('JSON / Raw')
    expect(html).toContain('emmas_diary_payload')
    expect(html).toContain('Supports expressions. Invalid JSON will be rejected before execution.')
  })

  it('renders method lifecycle hooks (on_init, on_success, on_error)', () => {
    const node = {
      id: 'http_6',
      type: 'http_request',
      parameters: {
        method: 'POST',
        url: 'https://api.example.com/submit',
        on_init_headers: { 'X-Trace-Id': 'trace_1' },
        on_success_expression: '{{ $response.body.items }}',
        on_error_action: 'fallback_data',
        on_error_fallback: { status: 'fallback' },
      },
    }
    const html = renderToStaticMarkup(
      React.createElement(HttpRequestNodeEditor, {
        node,
        onParamsChange: () => {},
      })
    )
    expect(html).toContain('Method Lifecycle Hooks')
    expect(html).toContain('on_init (Pre-Request Transform)')
    expect(html).toContain('on_success (Post-Response Transform)')
    expect(html).toContain('on_error (Error &amp; Fallback Handling)')
    expect(html).toContain('Return fallback data and continue')
  })
})
