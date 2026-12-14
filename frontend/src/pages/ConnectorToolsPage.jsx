import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import PageHeader from '../components/shared/PageHeader'
import EmptyState from '../components/shared/EmptyState'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import SearchableSelect from '../components/SearchableSelect'
import { api } from '../api'

export default function ConnectorToolsPage() {
  const [tools, setTools] = useState([])
  const [credentials, setCredentials] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [search, setSearch] = useState('')
  const [riskFilter, setRiskFilter] = useState('all')
  const [selected, setSelected] = useState(null)
  const [credentialId, setCredentialId] = useState('')
  const [paramsText, setParamsText] = useState('{}')
  const [confirmWrite, setConfirmWrite] = useState(false)
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState(null)
  const [runError, setRunError] = useState(null)

  useEffect(() => {
    let active = true
    Promise.all([api.listConnectorTools(), api.listCredentials()])
      .then(([toolRows, credRows]) => {
        if (!active) return
        setTools(Array.isArray(toolRows) ? toolRows : [])
        setCredentials(Array.isArray(credRows) ? credRows : [])
      })
      .catch((err) => { if (active) setError(err?.message || 'Failed to load connector tools.') })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
  }, [])

  const filtered = useMemo(() => {
    const query = search.trim().toLowerCase()
    return tools.filter((tool) => {
      if (riskFilter !== 'all' && tool.risk !== riskFilter) return false
      if (!query) return true
      return `${tool.connector_key} ${tool.operation} ${tool.display_name} ${tool.description}`.toLowerCase().includes(query)
    })
  }, [tools, search, riskFilter])

  function openTool(tool) {
    setSelected(tool)
    setResult(null)
    setRunError(null)
    setConfirmWrite(false)
    setParamsText('{}')
    const match = credentials.find((cred) => tool.credential_types?.includes(cred.type))
    setCredentialId(match?.id || '')
  }

  async function runTool() {
    if (!selected) return
    let params
    try {
      params = JSON.parse(paramsText || '{}')
    } catch {
      setRunError('Params must be valid JSON.')
      return
    }
    setRunning(true)
    setRunError(null)
    setResult(null)
    try {
      const response = await api.executeConnectorTool({
        connector_key: selected.connector_key,
        operation: selected.operation,
        params,
        credential_id: credentialId || null,
        confirm_write: Boolean(confirmWrite),
      })
      setResult(response)
    } catch (err) {
      setRunError(err?.message || 'Connector tool failed.')
    } finally {
      setRunning(false)
    }
  }

  const credentialOptions = useMemo(() => {
    if (!selected) return []
    return credentials
      .filter((cred) => selected.credential_types?.includes(cred.type))
      .map((cred) => ({ value: cred.id, label: `${cred.name} (${cred.type})` }))
  }, [credentials, selected])

  return (
    <div className="page" style={{ padding: '1.5rem', maxWidth: 1200, margin: '0 auto' }}>
      <PageHeader
        title="Connector Tools"
        description="Run connector operations as tools. Read tools run directly; write tools require explicit confirmation."
      />

      <div className="toolbar" style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
        <input
          className="search-input"
          placeholder="Search connector tools."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          aria-label="Search connector tools"
          style={{ flex: 1, minWidth: 240 }}
        />
        <select className="glass-select" value={riskFilter} onChange={(e) => setRiskFilter(e.target.value)} aria-label="Filter by risk">
          <option value="all">All risks</option>
          <option value="read">Read only</option>
          <option value="write">Write</option>
        </select>
        <span className="hint" style={{ alignSelf: 'center' }}>{filtered.length} of {tools.length}</span>
      </div>

      {loading ? (
        <LoadingSkeleton lines={6} />
      ) : error ? (
        <div className="banner-inline err">{error}</div>
      ) : filtered.length === 0 ? (
        <EmptyState title="No connector tools match" description="Try a different search or risk filter." />
      ) : (
        <div style={{ display: 'grid', gap: 8 }}>
          {filtered.map((tool) => (
            <div key={tool.name} className="card" style={{ padding: 14, display: 'grid', gap: 8 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'start', flexWrap: 'wrap' }}>
                <div>
                  <strong style={{ fontSize: 14 }}>{tool.display_name}</strong>
                  <div className="hint" style={{ fontSize: 11 }}>{tool.name}</div>
                </div>
                <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                  <span className="badge" style={{ color: tool.risk === 'read' ? '#34d399' : '#fb923c' }}>{tool.risk}</span>
                  <button type="button" className="primary small" onClick={() => openTool(tool)}>Run</button>
                </div>
              </div>
              <p className="hint" style={{ margin: 0, fontSize: 12 }}>{tool.description}</p>
              <details>
                <summary className="hint" style={{ cursor: 'pointer', fontSize: 11 }}>Input schema</summary>
                <pre style={{ maxHeight: 240, overflow: 'auto', fontSize: 11 }}>{JSON.stringify(tool.input_schema, null, 2)}</pre>
              </details>
            </div>
          ))}
        </div>
      )}

      {selected && createPortal((
        <div className="modal-overlay" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setSelected(null) }}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="connector-tool-run-title" style={{ maxWidth: 680, width: '100%', maxHeight: '88vh', overflow: 'auto' }}>
            <div className="modal-header">
              <div>
                <h2 id="connector-tool-run-title" style={{ margin: 0 }}>Run connector tool</h2>
                <p className="hint" style={{ margin: '4px 0 0' }}>{selected.display_name}</p>
              </div>
              <button type="button" className="ghost" onClick={() => setSelected(null)} aria-label="Close connector tool">✕</button>
            </div>
            <div className="modal-body" style={{ display: 'grid', gap: 12 }}>
              <label>
                Credential
                <SearchableSelect
                  value={credentialId}
                  onChange={setCredentialId}
                  options={credentialOptions}
                  placeholder="Choose a credential"
                  searchPlaceholder="Search credentials"
                  clearable={false}
                />
              </label>
              <label>
                Params (JSON)
                <textarea
                  className="dncp-input dncp-textarea"
                  rows={10}
                  value={paramsText}
                  onChange={(e) => setParamsText(e.target.value)}
                  spellCheck={false}
                />
              </label>
              {selected.risk === 'write' && (
                <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <input type="checkbox" checked={confirmWrite} onChange={(e) => setConfirmWrite(e.target.checked)} />
                  I confirm this operation may change remote data.
                </label>
              )}
              <button
                type="button"
                className="primary"
                onClick={runTool}
                disabled={running || (selected.risk === 'write' && !confirmWrite)}
              >
                {running ? 'Running…' : `Run ${selected.operation}`}
              </button>
              {runError && <div className="banner-inline err">{runError}</div>}
              {result && (
                <div>
                  <h3 style={{ fontSize: 13 }}>Result</h3>
                  <pre style={{ maxHeight: 320, overflow: 'auto', fontSize: 11 }}>{JSON.stringify(result, null, 2)}</pre>
                </div>
              )}
            </div>
          </div>
        </div>
      ), document.body)}
    </div>
  )
}
