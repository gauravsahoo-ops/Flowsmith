import { useState, useMemo, useEffect, useRef } from 'react'
import Button from './shared/Button'
import { WebhookDeliveryLog } from './WebhookDeliveryLog'
import { api } from '../api'
import { useCredentialStore } from '../stores/credentialStore'
import { useWorkflowStore } from '../stores/workflowStore'
import { useExecutionStore } from '../stores/executionStore'
import './WebhookNodeEditor.css'

const HTTP_METHODS = ['POST', 'GET', 'PUT', 'PATCH', 'DELETE']

const PROVIDER_INFO = {
  github_trigger: {
    provider: 'github',
    label: 'GitHub',
    credentialType: 'github',
    configFields: [
      { key: 'repository', label: 'Repository (owner/repo)', placeholder: 'acme/automation' },
      { key: 'events', label: 'Events (comma-separated)', placeholder: 'push,pull_request' },
    ],
  },
  gitlab_trigger: {
    provider: 'gitlab',
    label: 'GitLab',
    credentialType: 'gitlab',
    configFields: [
      { key: 'project', label: 'Project (group/project)', placeholder: 'acme/automation' },
      { key: 'events', label: 'Events (comma-separated)', placeholder: 'push,merge_request,tag_push' },
    ],
    secretLabel: 'Webhook token (optional; generated if left blank)',
  },
  stripe_trigger: {
    provider: 'stripe',
    label: 'Stripe',
    credentialType: 'stripe',
    configFields: [
      { key: 'events', label: 'Stripe events (comma-separated)', placeholder: 'invoice.paid' },
    ],
  },
  shopify_trigger: {
    provider: 'shopify',
    label: 'Shopify',
    credentialType: 'shopify',
    configFields: [
      { key: 'topic', label: 'Webhook topic', placeholder: 'orders/create' },
    ],
    secretLabel: 'Shopify app client secret (required for HMAC verification)',
  },
  typeform_trigger: {
    provider: 'typeform',
    label: 'Typeform',
    credentialType: 'typeform',
    configFields: [
      { key: 'form_id', label: 'Typeform form ID', placeholder: 'abc123' },
    ],
  },
  slack_trigger: {
    provider: 'slack',
    label: 'Slack',
    credentialType: 'slack-oauth2',
    supported: false,
    note: 'Slack Events API requests are configured in the Slack app dashboard. Automatic registration is not supported.',
  },
  hubspot_trigger: {
    provider: 'hubspot',
    label: 'HubSpot',
    credentialType: 'hubspot_developer',
    configFields: [
      {
        key: 'events',
        label: 'Event types (comma-separated)',
        placeholder: 'contact.creation,deal.propertyChange:dealstage',
        hint: 'Property-change events need :property (e.g. contact.propertyChange:email). Supports contact, company, deal, ticket and conversation creation/deletion/propertyChange events.',
      },
      {
        key: 'max_concurrent_requests',
        label: 'Max concurrent requests (optional)',
        placeholder: '10',
        hint: 'HubSpot requires a value between 6 and 100; defaults to 10.',
      },
    ],
  },
}

export default function WebhookNodeEditor({ node, onParamsChange, workflowId }) {
  const params = node?.parameters || {}
  const path = params.path || ''
  const method = params.method || 'POST'
  const respond = Boolean(params.respond)

  const [activeCodeTab, setActiveCodeTab] = useState('curl')
  const [copied, setCopied] = useState(false)
  const [testPayload, setTestPayload] = useState(
    JSON.stringify(
      {
        event: 'user.signup',
        user: { id: 'usr_101', name: 'Dev User', email: 'dev@example.com' },
      },
      null,
      2
    )
  )
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState(null)
  const [viewTab, setViewTab] = useState('config') // config | deliveries
  const [listening, setListening] = useState(false)
  const [capturedEvent, setCapturedEvent] = useState(null)
  const [showWebhookSecret, setShowWebhookSecret] = useState(false)
  const listenStartTimeRef = useRef(null)

  const providerInfo = node?.type ? PROVIDER_INFO[node.type] : null
  const provider = providerInfo?.provider
  const credentials = useCredentialStore((s) => s.credentials)
  const loadCredentials = useCredentialStore((s) => s.load)
  const isWorkflowDirty = useWorkflowStore((s) => s._dirty)
  const isWorkflowActive = useWorkflowStore((s) => Boolean(s.workflow?.active))
  const [providerCredentialId, setProviderCredentialId] = useState('')
  const [providerConfig, setProviderConfig] = useState({})
  const [providerSecret, setProviderSecret] = useState('')
  const [providerRegistration, setProviderRegistration] = useState(null)
  const [providerBusy, setProviderBusy] = useState(false)
  const [providerError, setProviderError] = useState(null)

  useEffect(() => {
    if (!provider) return
    loadCredentials().catch(() => {})
  }, [provider, loadCredentials])

  useEffect(() => {
    if (!provider) return
    if (provider === 'github') {
      setProviderConfig({ repository: '', events: 'push' })
    } else if (provider === 'gitlab') {
      setProviderConfig({ project: '', events: 'push,merge_request' })
    } else if (provider === 'stripe') {
      setProviderConfig({ events: 'invoice.paid' })
    } else if (provider === 'shopify') {
      setProviderConfig({ topic: 'orders/create' })
    } else if (provider === 'typeform') {
      setProviderConfig({ form_id: '' })
    } else {
      setProviderConfig({})
    }
    setProviderSecret('')
    setProviderError(null)
  }, [provider])

  useEffect(() => {
    if (!provider || !workflowId) return
    let cancelled = false
    api
      .listProviderWebhooks(workflowId)
      .then((rows) => {
        if (cancelled) return
        const list = Array.isArray(rows) ? rows : []
        setProviderRegistration(list.find((row) => row.node_id === node?.id) || null)
      })
      .catch(() => {
        if (!cancelled) setProviderRegistration(null)
      })
    return () => {
      cancelled = true
    }
  }, [workflowId, node?.id, provider])

  const providerCredentials = useMemo(
    () => (credentials || []).filter((credential) => credential.type === providerInfo?.credentialType),
    [credentials, providerInfo?.credentialType]
  )

  const buildProviderConfig = () => {
    const config = {}
    for (const field of providerInfo?.configFields || []) {
      const value = String(providerConfig[field.key] || '').trim()
      if (field.key === 'events') {
        config.events = value.split(',').map((event) => event.trim()).filter(Boolean)
      } else if (value) {
        config[field.key] = value
      }
    }
    return config
  }

  const handleProviderRegister = async () => {
    if (!workflowId || !node?.id || !providerCredentialId) {
      setProviderError('Select a provider credential first.')
      return
    }
    setProviderBusy(true)
    setProviderError(null)
    try {
      const registration = await api.registerProviderWebhook({
        workflow_id: workflowId,
        node_id: node.id,
        credential_id: providerCredentialId,
        config: buildProviderConfig(),
        signing_secret: providerSecret || undefined,
      })
      setProviderRegistration(registration)
    } catch (err) {
      setProviderError(err.message || 'Provider registration failed.')
    } finally {
      setProviderBusy(false)
    }
  }

  const handleProviderUnregister = async (force = false) => {
    if (!providerRegistration) return
    setProviderBusy(true)
    setProviderError(null)
    try {
      const result = await api.unregisterProviderWebhook(providerRegistration.id, force)
      if (result?.cleanup_pending) {
        setProviderRegistration((current) => (
          current
            ? {
                ...current,
                status: 'orphaned',
                last_error: 'Provider cleanup is pending; Flowsmith will retry automatically.',
              }
            : current
        ))
      } else {
        setProviderRegistration(null)
      }
    } catch (err) {
      setProviderError(err.message || 'Provider unregister failed.')
      setProviderRegistration((current) => (
        current ? { ...current, status: 'error', last_error: err.message } : current
      ))
    } finally {
      setProviderBusy(false)
    }
  }

  const generateSecurePath = () => {
    const prefix = providerInfo?.provider || 'webhook'
    const random = typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function'
      ? crypto.randomUUID().replaceAll('-', '')
      : `${Date.now()}${Math.random().toString(16).slice(2)}`
    onParamsChange({ ...params, path: `${prefix}-${random}` })
  }

  useEffect(() => {
    if (!listening) return
    listenStartTimeRef.current = Date.now()
    const timer = setInterval(async () => {
      try {
        const { data } = await api.listWebhookDeliveries({
          workflow_id: workflowId,
          page: 1,
          pageSize: 3,
        })
        if (Array.isArray(data) && data.length > 0) {
          const latest = data[0]
          const deliveryTime = new Date(latest.created_at).getTime()
          if (deliveryTime >= (listenStartTimeRef.current || 0) - 2000) {
            setListening(false)
            setCapturedEvent(latest)
            if (latest.request_body) {
              setTestPayload(
                typeof latest.request_body === 'string'
                  ? latest.request_body
                  : JSON.stringify(latest.request_body, null, 2)
              )
            }
          }
        }
      } catch (err) { console.error('[flowsmith] components/WebhookNodeEditor.jsx', err) }
    }, 1500)
    return () => clearInterval(timer)
  }, [listening, workflowId])

  const origin = typeof window !== 'undefined' ? window.location.origin : 'http://localhost:8000'
  const webhookUrl = useMemo(() => {
    if (!path) return `${origin}/api/webhooks/<your-path>`
    const base = `${origin}/api/webhooks/${encodeURIComponent(path)}`
    return respond ? `${base}?respond=true` : base
  }, [origin, path, respond])

  const webhookSecret = String(params.secret || '').trim()

  const generateWebhookSecret = () => {
    let secret = ''
    if (typeof crypto !== 'undefined' && typeof crypto.getRandomValues === 'function') {
      const bytes = new Uint8Array(24)
      crypto.getRandomValues(bytes)
      secret = Array.from(bytes, (b) => b.toString(16).padStart(2, '0')).join('')
    } else {
      secret = `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}${Math.random().toString(16).slice(2)}`
    }
    onParamsChange({ ...params, secret })
    setShowWebhookSecret(true)
  }

  const snippets = useMemo(() => {
    const authCurl = webhookSecret ? ` \\\n  -H "Authorization: Bearer ${webhookSecret}"` : ''
    const curl = `curl -X ${method} "${webhookUrl}" \\
  -H "Content-Type: application/json"${authCurl} \\
  -d '${testPayload.replace(/\n\s*/g, ' ')}'`

    const js = `const response = await fetch("${webhookUrl}", {
  method: "${method}",
  headers: { "Content-Type": "application/json"${webhookSecret ? `, "Authorization": "Bearer ${webhookSecret}"` : ''} },
  body: JSON.stringify(${testPayload})
});
const data = await response.json();
console.log(data);`

    const python = `import requests

url = "${webhookUrl}"
payload = ${testPayload}
headers = {${webhookSecret ? `"Authorization": "Bearer ${webhookSecret}"` : ''}}
response = requests.${method.toLowerCase()}(url, json=payload, headers=headers)
print(response.status_code, response.json())`

    return { curl, js, python }
  }, [method, webhookUrl, testPayload, webhookSecret])

  const handleCopyUrl = () => {
    navigator.clipboard.writeText(webhookUrl)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }

  const handleSendTest = async () => {
    if (!path) return
    setTesting(true)
    setTestResult(null)
    try {
      const wfStore = useWorkflowStore.getState()
      if (wfStore._dirty && wfStore.workflow?.id && typeof wfStore.save === 'function') {
        try {
          await wfStore.save()
        } catch (saveErr) {
          setTestResult({
            status: 0,
            statusText: 'Save Required',
            error: saveErr?.message || 'Save the workflow before dispatching a test webhook.',
            timestamp: new Date().toLocaleTimeString(),
          })
          return
        }
      }
      let bodyData = undefined
      if (method !== 'GET') {
        try {
          bodyData = JSON.parse(testPayload)
        } catch {
          bodyData = testPayload
        }
      }
      const activeNow = Boolean(useWorkflowStore.getState().workflow?.active)
      const wfId = useWorkflowStore.getState().workflow?.id || workflowId
      if (!activeNow && wfId) {
        const res = await api.run(wfId, {
          body: bodyData !== undefined ? bodyData : {},
          headers: { 'content-type': 'application/json' },
          query: {},
          params: {},
        })
        if (res?.execution_id) {
          useExecutionStore.getState().load(res.execution_id, { workflowId: wfId }).catch(() => {})
        }
        setTestResult({
          status: 202,
          statusText: 'Draft Test Run',
          data: {
            mode: 'draft_test',
            execution_id: res?.execution_id || null,
            note: 'Workflow is Inactive — ran authenticated draft test with sample payload. Activate workflow to arm public external webhook requests.',
          },
          timestamp: new Date().toLocaleTimeString(),
        })
        return
      }
      const res = await fetch(webhookUrl, {
        method,
        headers: {
          'Content-Type': 'application/json',
          ...(webhookSecret ? { Authorization: `Bearer ${webhookSecret}` } : {}),
        },
        body: bodyData ? JSON.stringify(bodyData) : undefined,
      })
      const text = await res.text()
      let parsed = text
      try {
        parsed = JSON.parse(text)
      } catch (err) { console.error('[flowsmith] components/WebhookNodeEditor.jsx', err) }
      setTestResult({
        status: res.status,
        statusText: res.statusText,
        data: parsed,
        timestamp: new Date().toLocaleTimeString(),
      })
    } catch (err) {
      setTestResult({
        status: 0,
        statusText: 'Network Error',
        error: err.message,
        timestamp: new Date().toLocaleTimeString(),
      })
    } finally {
      setTesting(false)
    }
  }

  return (
    <div className="webhook-editor" role="region" aria-label="Webhook Configuration">
      <div style={{ display: 'flex', gap: 6, marginBottom: 4 }}>
        <button
          type="button"
          className={`we-code-tab ${viewTab === 'config' ? 'active' : ''}`}
          onClick={() => setViewTab('config')}
        >
          Endpoint & Code
        </button>
        <button
          type="button"
          className={`we-code-tab ${viewTab === 'deliveries' ? 'active' : ''}`}
          onClick={() => setViewTab('deliveries')}
        >
          Recent Deliveries
        </button>
      </div>

      {viewTab === 'deliveries' ? (
        <div className="we-section">
          <WebhookDeliveryLog workflowId={workflowId} nodeId={node?.id} />
        </div>
      ) : (
        <>
          {/* Endpoint Configuration */}
          <div className="we-section">
            <div className="we-title">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71"/></svg>
              <span>Public Webhook Endpoint</span>
            </div>

            <div style={{ display: 'grid', gridTemplateColumns: '1fr 140px', gap: 12, marginBottom: 12 }}>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
                <span>Webhook Path Suffix (24+ chars; a-z, 0-9, -, _)</span>
                <input
                  type="text"
                  value={path}
                  placeholder="e.g. stripe-3f2a9c0b7d1e4a8f"
                  onChange={(e) => onParamsChange({ ...params, path: e.target.value })}
                  style={{
                    background: 'var(--panel-2, #090b10)',
                    border: '1px solid var(--border, rgba(255, 255, 255, 0.12))',
                    borderRadius: 6,
                    padding: '8px 10px',
                    color: 'var(--text, #fff)',
                    fontFamily: 'monospace',
                  }}
                />
                <button
                  type="button"
                  className="ghost"
                  style={{ alignSelf: 'flex-start', fontSize: 11, padding: '3px 8px' }}
                  onClick={generateSecurePath}
                >
                  Generate secure path
                </button>
              </label>

              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
                <span>HTTP Method</span>
                <select
                  value={method}
                  onChange={(e) => onParamsChange({ ...params, method: e.target.value })}
                  style={{
                    background: 'var(--panel-2, #090b10)',
                    border: '1px solid var(--border, rgba(255, 255, 255, 0.12))',
                    borderRadius: 6,
                    padding: '8px 10px',
                    color: 'var(--text, #fff)',
                  }}
                >
                  {HTTP_METHODS.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </label>
            </div>

            <label style={{ display: 'inline-flex', flexDirection: 'row', alignItems: 'center', gap: 8, fontSize: 12, marginBottom: 10, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={respond}
                onChange={(e) => onParamsChange({ ...params, respond: e.target.checked })}
              />
              <span>Wait for execution and return synchronous response</span>
            </label>

            <label style={{ display: 'inline-flex', flexDirection: 'row', alignItems: 'center', gap: 8, fontSize: 12, marginBottom: 14, cursor: 'pointer' }}>
              <input
                type="checkbox"
                checked={params.overlap_policy === 'queue' || Boolean(params.queue_concurrent)}
                onChange={(e) => onParamsChange({ ...params, overlap_policy: e.target.checked ? 'queue' : 'skip' })}
              />
              <span>Queue concurrent deliveries instead of skipping while a run is active</span>
            </label>

            {!providerInfo && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginBottom: 14, fontSize: 12 }}>
                <span>Webhook Secret / Token (required in production)</span>
                <div style={{ display: 'flex', gap: 8 }}>
                  <input
                    type={showWebhookSecret ? 'text' : 'password'}
                    value={params.secret || ''}
                    maxLength={256}
                    autoComplete="off"
                    placeholder="Required in production — sent as Authorization: Bearer <token>"
                    onChange={(e) => onParamsChange({ ...params, secret: e.target.value })}
                    style={{
                      flex: 1,
                      minWidth: 0,
                      background: 'var(--panel-2, #090b10)',
                      border: '1px solid var(--border, rgba(255, 255, 255, 0.12))',
                      borderRadius: 6,
                      padding: '8px 10px',
                      color: 'var(--text, #fff)',
                      fontFamily: 'monospace',
                    }}
                  />
                  <button
                    type="button"
                    className="ghost small"
                    onClick={() => setShowWebhookSecret((v) => !v)}
                  >
                    {showWebhookSecret ? 'Hide' : 'Show'}
                  </button>
                  <button
                    type="button"
                    className="ghost small"
                    onClick={generateWebhookSecret}
                  >
                    Generate
                  </button>
                </div>
                <span style={{ fontSize: 11, color: '#94a3b8', lineHeight: 1.4 }}>
                  Production requires this secret. Send it as <code>Authorization: Bearer &lt;secret&gt;</code>,{' '}
                  <code>x-webhook-token: &lt;secret&gt;</code>, or <code>?token=&lt;secret&gt;</code>.
                </span>
              </div>
            )}

            <div className="we-url-box">
              <span className="we-method-badge">{method}</span>
              <span className="we-url-text" title={webhookUrl}>
                {webhookUrl}
              </span>
              <button type="button" className="we-copy-btn" onClick={handleCopyUrl}>
                {copied ? (<span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>Copied</span>) : 'Copy URL'}
              </button>
            </div>
          </div>

          {/* Provider-side registration */}
          {providerInfo && (
            <div className="we-section">
              <div className="we-title">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M12 2v4"/><path d="M12 18v4"/><path d="m4.93 4.93 2.83 2.83"/><path d="m16.24 16.24 2.83 2.83"/><path d="M2 12h4"/><path d="M18 12h4"/><path d="m6.34 17.66-2.41 2.41"/><path d="m19.07 4.93-2.41 2.41"/></svg>
                <span>{providerInfo.label} Provider Webhook</span>
              </div>

              {providerInfo.supported === false ? (
                <p style={{ fontSize: 12, color: '#94a3b8', lineHeight: 1.5 }}>
                  {providerInfo.note}
                </p>
              ) : providerRegistration ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, fontSize: 12 }}>
                  <div style={{ color: '#34d399' }}>
                    Registered · {providerInfo.label} · external ID{' '}
                    <code>{providerRegistration.external_id}</code>
                  </div>
                  <div style={{ color: '#94a3b8', wordBreak: 'break-all' }}>
                    {providerRegistration.callback_url}
                  </div>
                  {providerRegistration.last_error && (
                    <div style={{ color: providerRegistration.status === 'orphaned' ? '#fbbf24' : '#f87171' }}>
                      {providerRegistration.last_error}
                    </div>
                  )}
                  <div style={{ display: 'flex', gap: 8 }}>
                    <button
                      type="button"
                      className="ghost"
                      onClick={() => handleProviderUnregister(false)}
                      disabled={providerBusy || providerRegistration.status === 'orphaned'}
                    >
                      {providerBusy ? 'Removing...' : 'Remove Provider Webhook'}
                    </button>
                    {(providerRegistration.status === 'error' || providerRegistration.status === 'orphaned') && (
                      <button
                        type="button"
                        className="ghost"
                        onClick={() => handleProviderUnregister(true)}
                        disabled={providerBusy}
                      >
                        {providerRegistration.status === 'orphaned'
                          ? 'Retry Provider Cleanup'
                          : 'Queue Provider Cleanup'}
                      </button>
                    )}
                  </div>
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10, fontSize: 12 }}>
                  <p style={{ color: '#94a3b8', margin: 0, lineHeight: 1.5 }}>
                    Create or update the webhook in {providerInfo.label} so events are delivered
                    to this workflow. The workflow must be active.
                  </p>

                  {(providerInfo.configFields || []).map((field) => (
                    <label key={field.key} style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      <span>{field.label}</span>
                      <input
                        type="text"
                        value={providerConfig[field.key] || ''}
                        placeholder={field.placeholder}
                        onChange={(e) => setProviderConfig((current) => ({
                          ...current,
                          [field.key]: e.target.value,
                        }))}
                        style={{
                          background: 'var(--panel-2, #090b10)',
                          border: '1px solid var(--border, rgba(255,255,255,0.12))',
                          borderRadius: 6,
                          padding: '8px 10px',
                          color: 'var(--text, #fff)',
                        }}
                      />
                      {field.hint && (
                        <span style={{ fontSize: 11, color: '#94a3b8', lineHeight: 1.4 }}>
                          {field.hint}
                        </span>
                      )}
                    </label>
                  ))}

                  {providerInfo.secretLabel && (
                    <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      <span>{providerInfo.secretLabel}</span>
                      <input
                        type="password"
                        value={providerSecret}
                        onChange={(e) => setProviderSecret(e.target.value)}
                        autoComplete="off"
                        style={{
                          background: 'var(--panel-2, #090b10)',
                          border: '1px solid var(--border, rgba(255,255,255,0.12))',
                          borderRadius: 6,
                          padding: '8px 10px',
                          color: 'var(--text, #fff)',
                        }}
                      />
                    </label>
                  )}

                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>{providerInfo.label} credential</span>
                    <select
                      value={providerCredentialId}
                      onChange={(e) => setProviderCredentialId(e.target.value)}
                      style={{
                        background: 'var(--panel-2, #090b10)',
                        border: '1px solid var(--border, rgba(255,255,255,0.12))',
                        borderRadius: 6,
                        padding: '8px 10px',
                        color: 'var(--text, #fff)',
                      }}
                    >
                      <option value="">Select a credential...</option>
                      {providerCredentials.map((credential) => (
                        <option key={credential.id} value={credential.id}>
                          {credential.name}
                        </option>
                      ))}
                    </select>
                    {providerCredentials.length === 0 && (
                      <span style={{ color: '#fbbf24' }}>
                        No {providerInfo.label} credential found. Create one in Credentials first.
                      </span>
                    )}
                  </label>

                  {providerError && <div style={{ color: '#f87171' }}>{providerError}</div>}
                  <div>
                    <button
                      type="button"
                      className="primary"
                      onClick={handleProviderRegister}
                      disabled={providerBusy || !providerCredentialId || !path}
                    >
                      {providerBusy ? 'Registering...' : `Register with ${providerInfo.label}`}
                    </button>
                  </div>
                </div>
              )}
              {providerError && providerRegistration && (
                <div style={{ color: '#f87171', fontSize: 12, marginTop: 8 }}>{providerError}</div>
              )}
            </div>
          )}

          {/* Code Snippet Generator */}
          <div className="we-section">
            <div className="we-title">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
              <span>cURL & Code Snippet Generator</span>
            </div>

            <div className="we-code-tabs">
              <button
                type="button"
                className={`we-code-tab ${activeCodeTab === 'curl' ? 'active' : ''}`}
                onClick={() => setActiveCodeTab('curl')}
              >
                cURL
              </button>
              <button
                type="button"
                className={`we-code-tab ${activeCodeTab === 'js' ? 'active' : ''}`}
                onClick={() => setActiveCodeTab('js')}
              >
                JavaScript (Fetch)
              </button>
              <button
                type="button"
                className={`we-code-tab ${activeCodeTab === 'python' ? 'active' : ''}`}
                onClick={() => setActiveCodeTab('python')}
              >
                Python (Requests)
              </button>
            </div>

            <pre className="we-code-snippet">{snippets[activeCodeTab]}</pre>
          </div>

          {/* Interactive Test Webhook Sender */}
          <div className="we-section">
            <div className="we-title">
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ color: '#38bdf8' }}><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
              <span>Send Sample Test Webhook</span>
            </div>

            <div className="we-test-area">
              <span style={{ fontSize: 11, color: '#94a3b8' }}>Test JSON Payload:</span>
              <textarea
                className="we-test-textarea"
                value={testPayload}
                onChange={(e) => setTestPayload(e.target.value)}
                placeholder="Enter JSON payload"
              />

              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <Button
                  variant="primary"
                  onClick={handleSendTest}
                  disabled={testing || !path}
                  style={{
                    background: 'linear-gradient(135deg, #10b981 0%, #8b5cf6 50%, #d946ef 100%)',
                    border: 'none',
                    fontWeight: 600,
                  }}
                >
                  {testing ? 'Sending…' : (<span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}><svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>Dispatch Test Webhook</span>)}
                </Button>
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    setCapturedEvent(null)
                    setListening((v) => !v)
                  }}
                  disabled={!path}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    borderColor: listening ? 'var(--accent, #10b981)' : 'var(--border)',
                    color: listening ? 'var(--accent, #34d399)' : 'var(--text)',
                    fontSize: 12,
                    fontWeight: 600,
                    padding: '8px 12px',
                    borderRadius: 6,
                  }}
                >
                  {listening ? (
                    <>
                      <span className="app-topbar-context-dot" style={{ background: '#34d399' }} />
                      <span>Listening for external events…</span>
                    </>
                  ) : (
                    <>
                      <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                        <path d="M4.9 19.1C1 15.2 1 8.8 4.9 4.9" />
                        <path d="M7.8 16.2c-2.3-2.3-2.3-6.1 0-8.5" />
                        <circle cx="12" cy="12" r="2" />
                        <path d="M16.2 7.8c2.3 2.3 2.3 6.1 0 8.5" />
                        <path d="M19.1 4.9C23 8.8 23 15.2 19.1 19.1" />
                      </svg>
                      <span>Listen for Test Event</span>
                    </>
                  )}
                </button>
                {!path && (
                  <span style={{ fontSize: 11, color: '#f87171' }}>Please enter a webhook path suffix first.</span>
                )}
                {path && !isWorkflowActive && (
                  <span style={{ fontSize: 11, color: '#94a3b8' }}>Inactive draft: dispatches draft test run{isWorkflowDirty ? ' (auto-saves edits)' : ''}.</span>
                )}
                {path && isWorkflowActive && isWorkflowDirty && (
                  <span style={{ fontSize: 11, color: '#94a3b8' }}>Unsaved changes will save automatically before dispatch.</span>
                )}
              </div>

              {capturedEvent && (
                <div
                  style={{
                    marginTop: 10,
                    padding: '8px 12px',
                    borderRadius: 6,
                    background: 'rgba(16, 185, 129, 0.1)',
                    border: '1px solid rgba(16, 185, 129, 0.3)',
                    color: '#34d399',
                    fontSize: 12,
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                  }}
                >
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                    <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>
                    <strong>Live payload captured from incoming webhook!</strong> (HTTP {capturedEvent.response_status || 200})
                  </span>
                  <button type="button" className="ghost small" onClick={() => setCapturedEvent(null)} style={{ padding: '2px 6px' }}>Dismiss</button>
                </div>
              )}

              {testResult && (
                <div
                  className="we-test-result"
                  style={{
                    background: testResult.status >= 200 && testResult.status < 300 ? 'rgba(16, 185, 129, 0.1)' : 'rgba(239, 68, 68, 0.1)',
                    borderColor: testResult.status >= 200 && testResult.status < 300 ? 'rgba(16, 185, 129, 0.3)' : 'rgba(239, 68, 68, 0.3)',
                    color: testResult.status >= 200 && testResult.status < 300 ? '#6ee7b7' : '#fca5a5',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 4 }}>
                    <strong>
                      {testResult.status > 0 ? `HTTP ${testResult.status} ` : ''}{testResult.statusText}
                    </strong>
                    <span style={{ fontSize: 11 }}>{testResult.timestamp}</span>
                  </div>
                  <pre
                    style={{
                      margin: 0,
                      fontSize: 11,
                      fontFamily: 'monospace',
                      maxHeight: 120,
                      overflow: 'auto',
                    }}
                  >
                    {JSON.stringify(testResult.data || testResult.error, null, 2)}
                  </pre>
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  )
}
