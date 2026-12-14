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
        if (safe.length > 0) setWorkspaceId(safe[0].id)
      })
      .catch((err) => setError(err?.message || 'Failed to load workspaces.'))
  }, [])

  useEffect(() => {
    if (!workspaceId) return undefined
    let active = true
    setConfig(null)
    setNotice(null)
    setError(null)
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
    <div className="page" style={{ padding: '1.5rem', maxWidth: 980, margin: '0 auto' }}>
      <PageHeader
        title="Source Control"
        description="Version workspace workflows in Git. Credentials and secrets are never exported."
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

        <form onSubmit={save} style={{ display: 'grid', gap: 12 }}>
          <label>
            Repository URL
            <input
              className="dncp-input"
              value={repoUrl}
              onChange={(e) => setRepoUrl(e.target.value)}
              placeholder="https://github.com/org/repo.git"
              required
            />
          </label>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 2fr', gap: 10 }}>
            <label>
              Branch
              <input className="dncp-input" value={branch} onChange={(e) => setBranch(e.target.value)} />
            </label>
            <label>
              Directory
              <input className="dncp-input" value={directory} onChange={(e) => setDirectory(e.target.value)} />
            </label>
          </div>
          <label>
            Access token {config?.has_token ? '(saved; leave blank to keep)' : '(optional for public repos)'}
            <input
              className="dncp-input"
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              placeholder={config?.has_token ? '••••••••' : 'Git access token'}
            />
          </label>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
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
        </form>

        <p className="hint" style={{ margin: 0, fontSize: 11 }}>
          Export writes sanitized workflow JSON to <code>{directory}</code>. Import creates new inactive draft workflows;
          credentials are re-bound locally and never leave Flowsmith.
        </p>

        {result && (
          <pre style={{ maxHeight: 260, overflow: 'auto', fontSize: 11 }}>{JSON.stringify(result, null, 2)}</pre>
        )}
      </div>
    </div>
  )
}
