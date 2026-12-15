import { useEffect, useMemo, useState } from 'react'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'

const PROVIDERS = [
  { id: 'google_drive', label: 'Google Drive', credential: 'google_drive' },
  { id: 'google_sheets', label: 'Google Sheets', credential: 'google_sheets' },
  { id: 'microsoft_graph', label: 'Microsoft Graph / OneDrive', credential: 'microsoft_graph' },
]

export default function TriggerSubscriptionsPage() {
  const [workflows, setWorkflows] = useState([])
  const [credentials, setCredentials] = useState([])
  const [subscriptions, setSubscriptions] = useState([])
  const [workflowId, setWorkflowId] = useState('')
  const [provider, setProvider] = useState('google_drive')
  const [resource, setResource] = useState('')
  const [credentialId, setCredentialId] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  useEffect(() => {
    Promise.all([api.listWorkflows({ pageSize: 100 }), api.listCredentials()])
      .then(([workflowRows, credentialRows]) => {
        const wf = Array.isArray(workflowRows) ? workflowRows : []
        setWorkflows(wf)
        setCredentials(Array.isArray(credentialRows) ? credentialRows : [])
        if (wf.length > 0) setWorkflowId((current) => current || wf[0].id)
      })
      .catch((err) => setError(err?.message || 'Failed to load data.'))
  }, [])

  const refresh = () => {
    api.listTriggerSubscriptions()
      .then((rows) => setSubscriptions(Array.isArray(rows) ? rows : []))
      .catch((err) => setError(err?.message || 'Failed to load subscriptions.'))
  }

  useEffect(refresh, []) // eslint-disable-line react-hooks/exhaustive-deps

  const credentialOptions = useMemo(() => {
    const type = PROVIDERS.find((item) => item.id === provider)?.credential
    return credentials.filter((cred) => cred.type === type)
  }, [credentials, provider])

  async function create(e) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.createTriggerSubscription({
        workflow_id: workflowId,
        provider,
        resource: resource.trim(),
        credential_id: credentialId || credentialOptions[0]?.id,
      })
      setNotice('Subscription created.')
      setResource('')
      refresh()
    } catch (err) {
      setError(err?.message || 'Failed to create subscription.')
    } finally {
      setBusy(false)
    }
  }

  async function remove(id) {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.deleteTriggerSubscription(id)
      setNotice('Subscription removed.')
      refresh()
    } catch (err) {
      setError(err?.message || 'Failed to delete subscription.')
    } finally {
      setBusy(false)
    }
  }

  async function renew(id) {
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.renewTriggerSubscription(id)
      setNotice('Subscription renewed.')
      refresh()
    } catch (err) {
      setError(err?.message || 'Renewal failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page trigger-subscriptions-page">
      <PageHeader
        title="Trigger Subscriptions"
        description="Register and renew Google Drive/Sheets and Microsoft Graph change notifications for workflow webhooks."
      />
      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}

      <div className="ui-split-grid">
        <section className="surface-card">
          <div className="surface-card-head">
            <div>
              <h2>Register a subscription</h2>
              <p>Choose a webhook-backed workflow and connect it to a provider change feed.</p>
            </div>
          </div>
          <form className="ui-form" onSubmit={create}>
            <label className="ui-field">
              <span className="ui-field-label">Workflow (must have an active webhook trigger)</span>
              <select className="glass-select" value={workflowId} onChange={(e) => setWorkflowId(e.target.value)}>
                {workflows.length === 0 && <option value="">No workflows available</option>}
                {workflows.map((wf) => <option key={wf.id} value={wf.id}>{wf.name}</option>)}
              </select>
            </label>
            <div className="ui-form-grid">
              <label className="ui-field">
                <span className="ui-field-label">Provider</span>
                <select
                  className="glass-select"
                  value={provider}
                  onChange={(e) => {
                    setProvider(e.target.value)
                    setCredentialId('')
                  }}
                >
                  {PROVIDERS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
                </select>
              </label>
              <label className="ui-field">
                <span className="ui-field-label">Credential</span>
                <select className="glass-select" value={credentialId} onChange={(e) => setCredentialId(e.target.value)}>
                  <option value="">Latest matching credential</option>
                  {credentialOptions.map((cred) => <option key={cred.id} value={cred.id}>{cred.name}</option>)}
                </select>
              </label>
            </div>
            <label className="ui-field">
              <span className="ui-field-label">Resource</span>
              <input
                className="dncp-input"
                value={resource}
                onChange={(e) => setResource(e.target.value)}
                placeholder={provider === 'microsoft_graph' ? '/me/drive/root' : 'Drive file/spreadsheet ID'}
                required
              />
            </label>
            <div className="ui-inline-note neutral">
              <span>
                Google Drive and Sheets use <code>changes.watch</code>; Microsoft Graph uses drive subscriptions.
                Notifications are delivered to the workflow webhook URL.
              </span>
            </div>
            {credentialOptions.length === 0 && (
              <p className="hint" style={{ margin: 0 }}>Connect a matching credential first.</p>
            )}
            <div className="ui-form-actions">
              <button
                className="primary"
                type="submit"
                disabled={busy || !workflowId || !resource.trim() || credentialOptions.length === 0}
              >
                {busy ? 'Working…' : 'Create subscription'}
              </button>
            </div>
          </form>
        </section>

        <aside className="surface-card ui-aside-card">
          <h3>Before you register</h3>
          <ol className="ui-step-list">
            <li>
              <div>
                <strong>Arm a webhook trigger</strong>
                The workflow must contain an active webhook trigger to receive provider notifications.
              </div>
            </li>
            <li>
              <div>
                <strong>Set a public callback URL</strong>
                Provider subscriptions require <code>PUBLIC_URL</code> so Google or Microsoft can reach your webhook endpoint.
              </div>
            </li>
            <li>
              <div>
                <strong>Renew before expiry</strong>
                The worker renews expiring subscriptions automatically and the Renew action refreshes a registration on demand.
              </div>
            </li>
          </ol>
        </aside>
      </div>

      <section className="surface-card" style={{ marginTop: 16 }}>
        <div className="surface-card-head">
          <div>
            <h2>Active registrations</h2>
            <p>Provider channels and Graph subscriptions currently linked to your workflows.</p>
          </div>
          <span className="ui-count-pill">{subscriptions.length} registered</span>
        </div>
        {subscriptions.length === 0 ? (
          <p className="ui-empty-row">No trigger subscriptions registered.</p>
        ) : (
          <div className="subscription-list">
            {subscriptions.map((row) => {
              const providerLabel = PROVIDERS.find((item) => item.id === row.provider)?.label || row.provider
              return (
                <div key={row.id} className="subscription-row">
                  <div className="subscription-main">
                    <div className="subscription-title">
                      <span>{providerLabel}</span>
                      <span className={`status-pill ${row.status === 'active' ? 'status-success' : row.status === 'error' ? 'status-danger' : 'status-neutral'}`}>
                        {row.status}
                      </span>
                    </div>
                    <div className="subscription-meta">{row.webhook_path} · {row.resource}</div>
                    <div className="subscription-meta">
                      expires {row.expires_at ? new Date(row.expires_at).toLocaleString() : 'unknown'}
                    </div>
                  </div>
                  <div className="subscription-actions">
                    <button className="ghost small" onClick={() => renew(row.id)} disabled={busy}>Renew</button>
                    <button className="ghost small" onClick={() => remove(row.id)} disabled={busy}>Delete</button>
                  </div>
                </div>
              )
            })}
          </div>
        )}
      </section>
    </div>
  )
}
