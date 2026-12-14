import { useEffect, useState } from 'react'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'

export default function SourceControlPage() {
  const [workspaces, setWorkspaces] = useState([])
  const [workspaceId, setWorkspaceId] = useState('')
  const [config, setConfig] = useState(null)
  const [repoUrl, setRepoUrl] = useState('')
  const [branch, setBranch] = useState('main')
  const [directory, setDirectory] = useState('flowsmith/workflows')
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState(null)
  const [error, setError] = useState(null)
  const [result, setResult] = useState(null)

  useEffect(() => {
    api.listWorkspaces()
      .then((rows) => {
        const safe = Array.isArray(rows) ? rows : []
        setWorkspaces(safe)
        setWorkspaceId((current) => current || safe[0]?.id || '')
      })
      .catch((err) => setError(err?.message || 'Failed to load workspaces.'))
  }, [])

  useEffect(() => {
    if (!workspaceId) return undefined
    let active = true
    setConfig(null)
    setNotice(null)
    setError(null)
    setResult(null)
    api.getSourceControlConfig(workspaceId)
      .then((data) => {
        if (!active) return
        setConfig(data)
        setRepoUrl(data?.repo_url || '')
        setBranch(data?.branch || 'main')
        setDirectory(data?.directory || 'flowsmith/workflows')
        setToken('')
      })
      .catch((err) => { if (active) setError(err?.message || 'Failed to load source control.') })
    return () => { active = false }
  }, [workspaceId])

  async function save(e) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      await api.saveSourceControlConfig({
        workspace_id: workspaceId,
        repo_url: repoUrl.trim(),
        branch: branch.trim() || 'main',
        directory: directory.trim() || 'flowsmith/workflows',
        token: token.trim() || undefined,
      })
      const data = await api.getSourceControlConfig(workspaceId)
      setConfig(data)
      setNotice('Source control configuration saved.')
      setToken('')
    } catch (err) {
      setError(err?.message || 'Failed to save source control configuration.')
    } finally {
      setBusy(false)
    }
  }

  async function exportWorkflows() {
    setBusy(true)
    setError(null)
    setNotice(null)
    setResult(null)
    try {
      const data = await api.exportSourceControl(workspaceId)
      setResult(data)
      setNotice(`Exported ${data?.exported ?? 0} workflows${data?.committed ? ' and committed' : ''}.`)
    } catch (err) {
      setError(err?.message || 'Git export failed.')
    } finally {
      setBusy(false)
    }
  }

  async function importWorkflows() {
    setBusy(true)
    setError(null)
    setNotice(null)
    setResult(null)
    try {
      const data = await api.importSourceControl(workspaceId)
      setResult(data)
      setNotice(`Imported ${data?.count ?? 0} workflows as inactive drafts.`)
    } catch (err) {
      setError(err?.message || 'Git import failed.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page source-control-page">
      <PageHeader
        title="Source Control"
        description="Version workspace workflows in Git. Credentials and secrets are never exported."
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
              <h2>Repository connection</h2>
              <p>Choose the Git branch and folder that should mirror this workspace's workflows.</p>
            </div>
            {config?.has_token && <span className="ui-count-pill">token saved</span>}
          </div>

          <form className="ui-form" onSubmit={save}>
            <label className="ui-field">
              <span className="ui-field-label">Repository URL</span>
              <input
                className="dncp-input"
                value={repoUrl}
                onChange={(e) => setRepoUrl(e.target.value)}
                placeholder="https://github.com/org/repo.git"
                required
              />
            </label>
            <div className="ui-form-grid">
              <label className="ui-field">
                <span className="ui-field-label">Branch</span>
                <input className="dncp-input" value={branch} onChange={(e) => setBranch(e.target.value)} />
              </label>
              <label className="ui-field">
                <span className="ui-field-label">Directory</span>
                <input className="dncp-input" value={directory} onChange={(e) => setDirectory(e.target.value)} />
              </label>
            </div>
            <label className="ui-field">
              <span className="ui-field-label">
                Access token {config?.has_token ? '(saved; leave blank to keep)' : '(optional for public repos)'}
              </span>
              <input
                className="dncp-input"
                type="password"
                value={token}
                onChange={(e) => setToken(e.target.value)}
                placeholder={config?.has_token ? '••••••••' : 'Git access token'}
                autoComplete="new-password"
              />
            </label>
            <div className="ui-form-actions">
              <button className="primary" type="submit" disabled={busy || !workspaceId || !repoUrl.trim()}>
                {busy ? 'Saving…' : 'Save configuration'}
              </button>
              <button type="button" className="ghost" onClick={exportWorkflows} disabled={busy || !config?.configured}>
                Export to Git
              </button>
              <button type="button" className="ghost" onClick={importWorkflows} disabled={busy || !config?.configured}>
                Import from Git
              </button>
            </div>
            <p className="hint" style={{ margin: 0, fontSize: 11 }}>
              Export writes sanitized workflow JSON to <code>{directory}</code>. Import creates new inactive draft workflows;
              credentials are re-bound locally and never leave Flowsmith.
            </p>
          </form>

          {result && (
            <pre className="ui-code-block">{JSON.stringify(result, null, 2)}</pre>
          )}
        </section>

        <aside className="surface-card ui-aside-card">
          <h3>Safe Git sync</h3>
          <ol className="ui-step-list">
            <li>
              <div>
                <strong>Sanitized exports</strong>
                Workflow JSON is written to the configured branch and directory with credentials stripped.
              </div>
            </li>
            <li>
              <div>
                <strong>Draft-only imports</strong>
                Imported workflows arrive as new inactive drafts so nothing runs until you review and arm it.
              </div>
            </li>
            <li>
              <div>
                <strong>Tokens stay encrypted</strong>
                HTTPS access tokens are encrypted at rest and never returned by the API.
              </div>
            </li>
          </ol>
        </aside>
      </div>
    </div>
  )
}
