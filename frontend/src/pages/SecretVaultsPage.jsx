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
        setWorkspaceId((current) => current || safe[0]?.id || '')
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
    setNotice(null)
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

  const activeProvider = PROVIDERS.find((item) => item.id === provider)

  return (
    <div className="page secret-vaults-page">
      <PageHeader
        title="Secret Vaults"
        description="Workspace-scoped external secret stores. Credential references resolve against this workspace first, then instance settings."
      />
      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}

      <div className="ui-page-toolbar">
        <label className="ui-field">
          <span className="ui-field-label">Workspace</span>
          <select className="glass-select" value={workspaceId} onChange={(e) => setWorkspaceId(e.target.value)}>
            {workspaces.length === 0 && <option value="">No workspaces</option>}
            {workspaces.map((ws) => <option key={ws.id} value={ws.id}>{ws.name}</option>)}
          </select>
        </label>
      </div>

      <div className="ui-split-grid">
        <section className="surface-card">
          <div className="surface-card-head">
            <div>
              <h2>Provider configuration</h2>
              <p>Store encrypted connection settings for one external secret provider in this workspace.</p>
            </div>
            <span className="ui-count-pill">{vaults.length} configured</span>
          </div>

          {vaults.length === 0 ? (
            <p className="hint" style={{ margin: '0 0 18px' }}>
              No workspace vaults configured; instance/environment secrets are used.
            </p>
          ) : (
            <div className="vault-provider-list">
              {vaults.map((vault) => (
                <span key={vault.provider} className="badge vault-badge">
                  <strong>{vault.provider}</strong> configured
                  <button type="button" className="ghost small" onClick={() => remove(vault.provider)} disabled={busy}>
                    Remove
                  </button>
                </span>
              ))}
            </div>
          )}

          <form className="ui-form" onSubmit={save}>
            <label className="ui-field">
              <span className="ui-field-label">Provider</span>
              <select className="glass-select" value={provider} onChange={(e) => changeProvider(e.target.value)}>
                {PROVIDERS.map((item) => <option key={item.id} value={item.id}>{item.label}</option>)}
              </select>
            </label>
            <label className="ui-field">
              <span className="ui-field-label">Configuration (JSON, encrypted at rest)</span>
              <textarea
                className="dncp-input dncp-textarea"
                rows={10}
                value={configText}
                onChange={(e) => setConfigText(e.target.value)}
                spellCheck={false}
              />
            </label>
            <p className="hint" style={{ margin: 0, fontSize: 11 }}>
              Fields: {activeProvider?.fields.join(', ')}. Values are never returned by the API.
            </p>
            <div className="ui-form-actions">
              <button className="primary" type="submit" disabled={busy || !workspaceId}>
                {busy ? 'Saving…' : 'Save vault configuration'}
              </button>
            </div>
          </form>
        </section>

        <aside className="surface-card ui-aside-card">
          <h3>How resolution works</h3>
          <ol className="ui-step-list">
            <li>
              <div>
                <strong>Workspace config first</strong>
                Each credential resolves against the vault configured for its workspace.
              </div>
            </li>
            <li>
              <div>
                <strong>Reference providers in credentials</strong>
                Use <code>{'${secret:vault/path#field}'}</code> or the matching provider prefix in any credential value.
              </div>
            </li>
            <li>
              <div>
                <strong>Fallback to instance settings</strong>
                If a workspace has no config for that provider, environment-level secrets are used.
              </div>
            </li>
          </ol>
        </aside>
      </div>
    </div>
  )
}
