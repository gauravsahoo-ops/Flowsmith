import { useEffect, useState } from 'react'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'

const PROVIDERS = [
  { id: 'vault', label: 'HashiCorp Vault', fields: ['addr', 'token', 'mount', 'namespace'] },
  { id: 'aws', label: 'AWS Secrets Manager', fields: ['region', 'access_key_id', 'secret_access_key'] },
  { id: 'azure', label: 'Azure Key Vault', fields: ['tenant_id', 'client_id', 'client_secret', 'vault_url'] },
  { id: 'gcp', label: 'GCP Secret Manager', fields: ['project_id'] },
  { id: '1password', label: '1Password Connect', fields: ['host', 'token'] },
  { id: 'infisical', label: 'Infisical', fields: ['host', 'token', 'project_id', 'environment', 'secret_path'] },
]

const SAMPLE = {
  vault: { addr: 'https://vault.example.com', token: 'vault-token', mount: 'secret', namespace: '' },
  aws: { region: 'us-east-1', access_key_id: '', secret_access_key: '' },
  azure: { tenant_id: '', client_id: '', client_secret: '', vault_url: 'https://myvault.vault.azure.net' },
  gcp: { project_id: 'my-project' },
  '1password': { host: 'https://connect.example.com', token: '' },
  infisical: { host: 'https://app.infisical.com', token: '', project_id: '', environment: 'dev', secret_path: '/' },
}

export default function SecretVaultsPage() {
  const [workspaces, setWorkspaces] = useState([])
  const [workspaceId, setWorkspaceId] = useState('')
  const [vaults, setVaults] = useState([])
  const [provider, setProvider] = useState('vault')
  const [configText, setConfigText] = useState(JSON.stringify(SAMPLE.vault, null, 2))
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    api.listWorkspaces()
      .then((rows) => {
        const safe = Array.isArray(rows) ? rows : []
        setWorkspaces(safe)
        if (safe.length > 0) setWorkspaceId(safe[0].id)
      })
      .catch((err) => setError(err?.message || 'Failed to load workspaces.'))
  }, [])

  const refresh = () => {
    if (!workspaceId) return
    api.listSecretVaults(workspaceId)
      .then((rows) => setVaults(Array.isArray(rows) ? rows : []))
      .catch((err) => setError(err?.message || 'Failed to load vaults.'))
  }

  useEffect(refresh, [workspaceId]) // eslint-disable-line react-hooks/exhaustive-deps

  function changeProvider(next) {
    setProvider(next)
    setConfigText(JSON.stringify(SAMPLE[next] || {}, null, 2))
  }

  async function save(e) {
    e.preventDefault()
    let config
    try {
      config = JSON.parse(configText || '{}')
    } catch {
      setError('Configuration must be valid JSON.')
      return
    }
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.saveSecretVault({ workspace_id: workspaceId, provider, config })
      setNotice('Secret vault saved.')
      refresh()
    } catch (err) {
      setError(err?.message || 'Failed to save secret vault.')
    } finally {
      setBusy(false)
    }
  }

  async function remove(providerId) {
    setBusy(true)
    setError(null)
    try {
      await api.deleteSecretVault(providerId, workspaceId)
      setNotice('Secret vault removed.')
      refresh()
    } catch (err) {
      setError(err?.message || 'Failed to remove secret vault.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page" style={{ padding: '1.5rem', maxWidth: 980, margin: '0 auto' }}>
      <PageHeader
        title="Secret Vaults"
        description="Workspace-scoped external secret stores. Credential references resolve against this workspace first, then instance settings."
      />
      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}

      <div className="card" style={{ padding: 18, display: 'grid', gap: 12 }}>
        <label>
          Workspace
          <select className="glass-select" value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}>
            {workspaces.map((ws) => <option key={ws.id} value={ws.id}>{ws.name}</option>)}
          </select>
        </label>

        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          {vaults.map((vault) => (
            <span key={vault.provider} className="badge" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
              {vault.provider} configured
              <button type="button" className="ghost small" onClick={() => remove(vault.provider)} disabled={busy}>Remove</button>
            </span>
          ))}
          {vaults.length === 0 && <span className="hint">No workspace vaults configured; instance/environment secrets are used.</span>}
        </div>

        <form onSubmit={save} style={{ display: 'grid', gap: 12 }}>
          <label>
            Provider
            <select className="glass-select" value={provider} onChange={(e) => changeProvider(e.target.value)}>
              {PROVIDERS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
            </select>
          </label>
          <label>
            Configuration (JSON, encrypted at rest)
            <textarea
              className="dncp-input dncp-textarea"
              rows={10}
              value={configText}
              onChange={(e) => setConfigText(e.target.value)}
              spellCheck={false}
            />
          </label>
          <p className="hint" style={{ margin: 0, fontSize: 11 }}>
            Fields: {PROVIDERS.find((item) => item.id === provider)?.fields.join(', ')}. Values are never returned by the API.
          </p>
          <button className="primary" type="submit" disabled={busy || !workspaceId}>
            {busy ? 'Saving…' : 'Save vault configuration'}
          </button>
        </form>
      </div>
    </div>
  )
}
