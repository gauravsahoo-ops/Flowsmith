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
        if (wf.length > 0) setWorkflowId(wf[0].id)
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
    try {
      await api.deleteTriggerSubscription(id)
      refresh()
    } catch (err) {
      setError(err?.message || 'Failed to delete subscription.')
    } finally {
      setBusy(false)
    }
  }

  async function renew(id) {
    setBusy(true)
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
    <div className="page" style={{ padding: '1.5rem', maxWidth: 980, margin: '0 auto' }}>
      <PageHeader
        title="Trigger Subscriptions"
        description="Register and renew Google Drive/Sheets and Microsoft Graph change notifications for workflow webhooks."
      />
      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}

      <div className="card" style={{ padding: 18, display: 'grid', gap: 12, marginBottom: 16 }}>
        <form onSubmit={create} style={{ display: 'grid', gap: 12 }}>
          <label>
            Workflow (must have an active webhook trigger)
            <select className="glass-select" value={workflowId} onChange={(e) => setWorkflowId(e.target.value)}>
              {workflows.map((wf) => <option key={wf.id} value={wf.id}>{wf.name}</option>)}
            </select>
          </label>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
            <label>
              Provider
              <select className="glass-select" value={provider} onChange={(e) => { setProvider(e.target.value); setCredentialId('') }}>
                {PROVIDERS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
            <label>
              Credential
              <select className="glass-select" value={credentialId} onChange={(e) => setCredentialId(e.target.value)}>
                <option value="">Latest matching credential</option>
                {credentialOptions.map((cred) => <option key={cred.id} value={cred.id}>{cred.name}</option>)}
              </select>
            </label>
          </div>
          <label>
            Resource
            <input
              className="dncp-input"
              value={resource}
              onChange={(e) => setResource(e.target.value)}
              placeholder={provider === 'microsoft_graph' ? '/me/drive/root' : 'Drive file/spreadsheet ID'}
              required
            />
          </label>
          <button className="primary" type="submit" disabled={busy || !workflowId || !resource.trim() || credentialOptions.length === 0}>
            {busy ? 'Working…' : 'Create subscription'}
          </button>
          {credentialOptions.length === 0 && <p className="hint">Connect a matching credential first.</p>}
        </form>
      </div>

      <div className="card" style={{ padding: 18 }}>
        <h3 style={{ marginTop: 0, fontSize: 14 }}>Active registrations</h3>
        {subscriptions.length === 0 ? (
          <p className="hint">No trigger subscriptions registered.</p>
        ) : (
          <div style={{ display: 'grid', gap: 8 }}>
            {subscriptions.map((row) => (
              <div key={row.id} style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center', padding: 10, border: '1px solid var(--border)', borderRadius: 8 }}>
                <div>
                  <strong>{row.provider}</strong>
                  <div className="hint" style={{ fontSize: 11 }}>{row.webhook_path} · {row.resource}</div>
                  <div className="hint" style={{ fontSize: 11 }}>expires {row.expires_at ? new Date(row.expires_at).toLocaleString() : 'unknown'} · {row.status}</div>
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <button className="ghost small" onClick={() => renew(row.id)} disabled={busy}>Renew</button>
                  <button className="ghost small" onClick={() => remove(row.id)} disabled={busy}>Delete</button>
                </div>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
