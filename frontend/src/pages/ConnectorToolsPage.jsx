import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import PageHeader from '../components/shared/PageHeader'
import EmptyState from '../components/shared/EmptyState'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import SearchableSelect from '../components/SearchableSelect'
import { api } from '../api'

const PAGE_SIZE = 24

export default function ConnectorToolsPage() {
  const [tools, setTools] = useState([])
  const [credentials, setCredentials] = useState([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [search, setSearch] = useState('')
  const [riskFilter, setRiskFilter] = useState('all')
  const [page, setPage] = useState(1)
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

  const totalPages = Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))
  const safePage = Math.min(page, totalPages)
  const pageStart = (safePage - 1) * PAGE_SIZE
  const visibleTools = filtered.slice(pageStart, pageStart + PAGE_SIZE)

  function updateSearch(value) {
    setSearch(value)
    setPage(1)
  }

  function updateRisk(value) {
    setRiskFilter(value)
    setPage(1)
  }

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

  const pageEnd = Math.min(pageStart + PAGE_SIZE, filtered.length)

  return (
    <div className="page connector-tools-page">
      <PageHeader
        title="Connector Tools"
        description="Run connector operations as tools. Read tools run directly; write tools require explicit confirmation."
      />

      <div className="toolbar ui-toolbar">
        <div className="ui-search-wrap">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <input
            className="search-input"
            placeholder="Search connector tools."
            value={search}
            onChange={(e) => updateSearch(e.target.value)}
            aria-label="Search connector tools"
          />
        </div>
        <select className="glass-select" value={riskFilter} onChange={(e) => updateRisk(e.target.value)} aria-label="Filter by risk">
          <option value="all">All risks</option>
          <option value="read">Read only</option>
          <option value="write">Write</option>
        </select>
        <span className="ui-result-count">{filtered.length} of {tools.length}</span>
      </div>

      {loading ? (
        <LoadingSkeleton lines={6} />
      ) : error ? (
        <div className="banner-inline err">{error}</div>
      ) : filtered.length === 0 ? (
        <EmptyState title="No connector tools match" description="Try a different search or risk filter." />
      ) : (
        <>
          <div className="tool-list">
            {visibleTools.map((tool) => (
              <article key={tool.name} className="tool-card">
                <div className="tool-card-main">
                  <div className="tool-card-title-row">
                    <strong className="tool-card-title">{tool.display_name}</strong>
                    <code className="tool-card-id">{tool.name}</code>
                  </div>
                  <p className="tool-card-desc">{tool.description || 'No description provided.'}</p>
                  <div className="tool-card-meta">
                    <span className={`risk-pill risk-pill--${tool.risk}`}>{tool.risk}</span>
                    {tool.credential_types?.length > 0 && (
                      <span className="tool-credential-hint">credential: {tool.credential_types.join(', ')}</span>
                    )}
                    {tool.retryable && <span className="tool-credential-hint">retryable</span>}
                  </div>
                </div>
                <div className="tool-card-actions">
                  <button type="button" className="primary small" onClick={() => openTool(tool)}>Run</button>
                </div>
                <details className="tool-schema">
                  <summary>Input schema</summary>
                  <pre>{JSON.stringify(tool.input_schema, null, 2)}</pre>
                </details>
              </article>
            ))}
          </div>

          <div className="tool-pager">
            <span className="tool-pager-info">
              Showing {pageStart + 1}–{pageEnd} of {filtered.length} · Page {safePage} of {totalPages}
            </span>
            <div className="tool-pager-actions">
              <button
                type="button"
                className="ghost small"
                onClick={() => setPage((p) => Math.max(1, p - 1))}
                disabled={safePage <= 1}
              >
                Previous
              </button>
              <button
                type="button"
                className="ghost small"
                onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                disabled={safePage >= totalPages}
              >
                Next
              </button>
            </div>
          </div>
        </>
      )}

      {selected && createPortal((
        <div className="modal-overlay" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setSelected(null) }}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="connector-tool-run-title" style={{ maxWidth: 680 }}>
            <div className="modal-header">
              <div>
                <h2 id="connector-tool-run-title">Run connector tool</h2>
                <p className="hint" style={{ margin: '5px 0 0' }}>{selected.display_name}</p>
              </div>
              <button type="button" className="ghost" onClick={() => setSelected(null)} aria-label="Close connector tool">✕</button>
            </div>
            <div className="modal-body">
              <div className="tool-card-meta">
                <span className={`risk-pill risk-pill--${selected.risk}`}>{selected.risk}</span>
                <code className="tool-card-id">{selected.name}</code>
              </div>
              <label className="ui-field">
                <span className="ui-field-label">Credential</span>
                <SearchableSelect
                  value={credentialId}
                  onChange={setCredentialId}
                  options={credentialOptions}
                  placeholder="Choose a credential"
                  searchPlaceholder="Search credentials"
                  clearable={false}
                />
              </label>
              <label className="ui-field">
                <span className="ui-field-label">Params (JSON)</span>
                <textarea
                  className="dncp-input dncp-textarea"
                  rows={10}
                  value={paramsText}
                  onChange={(e) => setParamsText(e.target.value)}
                  spellCheck={false}
                />
              </label>
              {selected.risk === 'write' && (
                <label className="ui-check">
                  <input type="checkbox" checked={confirmWrite} onChange={(e) => setConfirmWrite(e.target.checked)} />
                  <span>I confirm this operation may change remote data.</span>
                </label>
              )}
              <div className="ui-form-actions">
                <button
                  type="button"
                  className="primary"
                  onClick={runTool}
                  disabled={running || (selected.risk === 'write' && !confirmWrite)}
                >
                  {running ? 'Running…' : `Run ${selected.operation}`}
                </button>
              </div>
              {runError && <div className="banner-inline err">{runError}</div>}
              {result && (
                <div>
                  <h3 style={{ fontSize: 12, margin: '0 0 4px', color: 'var(--text-dim)', textTransform: 'uppercase', letterSpacing: '.07em' }}>Result</h3>
                  <pre>{JSON.stringify(result, null, 2)}</pre>
                </div>
              )}
            </div>
          </div>
        </div>
      ), document.body)}
    </div>
  )
}
