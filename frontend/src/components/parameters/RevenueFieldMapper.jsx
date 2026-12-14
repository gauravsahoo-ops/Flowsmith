import { useEffect, useMemo, useState } from 'react'
import MappingField from '../MappingField'
import { api } from '../../api'

/**
 * Revenue field mapper: turns provider field metadata into a ready-to-run
 * `properties` / `record` / `data` object using upstream expressions.
 *
 * It is intentionally provider-agnostic. HubSpot and Salesforce expose live
 * schemas; Dynamics currently returns a clearly labelled standard fallback.
 */
export default function RevenueFieldMapper({
  open,
  onClose,
  connectorKey,
  objectName,
  credentialId,
  mapping = [],
  value = {},
  targetLabel = 'record',
  onApply,
}) {
  const [fields, setFields] = useState([])
  const [source, setSource] = useState('')
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState(null)
  const [search, setSearch] = useState('')
  const [mapped, setMapped] = useState({})

  useEffect(() => {
    if (!open) return undefined
    setMapped(value && typeof value === 'object' ? { ...value } : {})
    setSearch('')
    setError(null)
    if (!connectorKey || !objectName) {
      setFields([])
      setError('Choose an object first.')
      return undefined
    }
    let active = true
    setLoading(true)
    fetchFields(connectorKey, objectName, credentialId)
      .then((result) => {
        if (!active) return
        setFields(Array.isArray(result.fields) ? result.fields : [])
        setSource(result.source || '')
      })
      .catch((err) => {
        if (!active) return
        setFields([])
        setError(err?.message || 'Could not load fields.')
      })
      .finally(() => { if (active) setLoading(false) })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, connectorKey, objectName, credentialId])

  const visibleFields = useMemo(() => {
    const query = search.trim().toLowerCase()
    return fields.filter((field) => {
      if (!query) return true
      return `${field.name} ${field.label} ${field.type || ''}`.toLowerCase().includes(query)
    })
  }, [fields, search])

  const includedCount = Object.keys(mapped).filter((key) => mapped[key] !== undefined && mapped[key] !== '').length

  function setMappedField(name, next) {
    setMapped((prev) => {
      const copy = { ...prev }
      if (next === undefined || next === '') delete copy[name]
      else copy[name] = next
      return copy
    })
  }

  function apply() {
    const cleaned = {}
    for (const [key, val] of Object.entries(mapped)) {
      if (val !== undefined && val !== '') cleaned[key] = val
    }
    onApply?.(cleaned)
    onClose?.()
  }

  if (!open) return null

  return (
    <div className="modal-overlay" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose?.() }}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="revenue-field-mapper-title" style={{ maxWidth: 760, width: '100%', maxHeight: '88vh', overflow: 'auto' }}>
        <div className="modal-header">
          <div>
            <h2 id="revenue-field-mapper-title" style={{ margin: 0 }}>Map fields</h2>
            <p className="hint" style={{ margin: '4px 0 0' }}>
              {connectorKey} · {objectName} → {targetLabel}
            </p>
          </div>
          <button type="button" className="ghost" onClick={onClose} aria-label="Close field mapper">✕</button>
        </div>
        <div className="modal-body">
          {source === 'standard_fallback' && (
            <div className="banner-inline" style={{ marginBottom: 10, background: 'rgba(245,158,11,0.1)', border: '1px solid rgba(245,158,11,0.3)', color: '#fbbf24' }}>
              Dynamics field discovery is not available yet. These are common fields; verify names in your environment.
            </div>
          )}
          <div style={{ display: 'flex', gap: 8, marginBottom: 12, flexWrap: 'wrap' }}>
            <input
              className="search-input"
              placeholder="Search fields…"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              style={{ flex: 1, minWidth: 220 }}
            />
            <span className="hint" style={{ alignSelf: 'center' }}>{includedCount} mapped</span>
          </div>
          {loading ? (
            <p className="hint">Loading provider fields…</p>
          ) : error ? (
            <p className="hint" style={{ color: '#f87171' }}>{error}</p>
          ) : visibleFields.length === 0 ? (
            <p className="hint">No fields match.</p>
          ) : (
            <div style={{ display: 'grid', gap: 8 }}>
              {visibleFields.map((field) => {
                const active = mapped[field.name] !== undefined && mapped[field.name] !== ''
                return (
                  <div key={field.name} style={{ padding: 10, border: '1px solid var(--border)', borderRadius: 8, background: active ? 'rgba(52,211,153,0.04)' : 'transparent' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10, marginBottom: 6 }}>
                      <div>
                        <strong style={{ fontSize: 13 }}>{field.label || field.name}</strong>
                        <span className="hint" style={{ marginLeft: 8, fontSize: 11 }}>{field.name}</span>
                      </div>
                      <div style={{ display: 'flex', gap: 5 }}>
                        {field.required && <span className="badge" style={{ color: '#f87171' }}>required</span>}
                        <span className="badge">{field.type || 'string'}</span>
                      </div>
                    </div>
                    <MappingField
                      schema={{ title: '', placeholder: field.description || `Value for ${field.label || field.name}` }}
                      value={mapped[field.name] ?? ''}
                      onChange={(next) => setMappedField(field.name, next)}
                      path={field.name}
                      mapping={mapping}
                      showLabel={false}
                    />
                    {field.options?.length > 0 && (
                      <p className="hint" style={{ fontSize: 11, margin: '4px 0 0' }}>
                        Allowed: {field.options.slice(0, 8).map((opt) => opt.value).join(', ')}
                        {field.options.length > 8 ? '…' : ''}
                      </p>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </div>
        <div className="modal-footer" style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, padding: 16 }}>
          <button type="button" className="ghost" onClick={onClose}>Cancel</button>
          <button type="button" className="primary" onClick={apply} disabled={loading || Boolean(error)}>
            Apply {includedCount} field{includedCount === 1 ? '' : 's'}
          </button>
        </div>
      </div>
    </div>
  )
}

async function fetchFields(connectorKey, objectName, credentialId) {
  return api.connectorObjectFields(connectorKey, objectName, credentialId)
}
