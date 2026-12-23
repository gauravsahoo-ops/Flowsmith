import { useCallback, useDeferredValue, useEffect, useState, useMemo, useRef } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { useCredentialStore } from '../stores/credentialStore'
import { useWorkflowStore } from '../stores/workflowStore'
import PageHeader from '../components/shared/PageHeader'
import Tabs from '../components/shared/Tabs'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import EmptyState from '../components/shared/EmptyState'
import { NodeIcon } from '../components/NodeIcons'
import OpenApiImportModal from '../components/OpenApiImportModal'
import ConnectorPacksModal from '../components/ConnectorPacksModal'
import ConnectorVersionManager from '../components/ConnectorVersionManager'
import CoverageDashboard from '../components/CoverageDashboard'
import MCPServersPanel from '../features/mcp/MCPServersPanel'

import { CATEGORIES, matchesCategory } from '../utils/connectorCategories'
import { connectorSummaryText, summarizeConnectors } from '../utils/connectorStats'
import './IntegrationsPage.css'

export default function IntegrationsPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const searchInputRef = useRef(null)
  const [connectors, setConnectors] = useState([])
  const [nodeCount, setNodeCount] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [search, setSearch] = useState('')
  const deferredSearch = useDeferredValue(search)
  const [visibleLimit, setVisibleLimit] = useState(60)
  const [category, setCategory] = useState('all')
  const [selectedConnector, setSelectedConnector] = useState(null)
  const [openApiModalOpen, setOpenApiModalOpen] = useState(false)
  const [packsModalOpen, setPacksModalOpen] = useState(false)
  const [detailLoading, setDetailLoading] = useState(false)
  const [fullDetail, setFullDetail] = useState(null)
  const [trustDetail, setTrustDetail] = useState(null)
  const [versionDetail, setVersionDetail] = useState(null)
  const [mainTab, setMainTab] = useState(() => {
    const initial = searchParams.get('tab')
    return ['marketplace', 'coverage', 'mcp', 'versions'].includes(initial) ? initial : 'marketplace'
  })
  const [versionUpdateCount, setVersionUpdateCount] = useState(0)
  const [versionFocusKey, setVersionFocusKey] = useState(() => searchParams.get('connector') || '')
  const [versionFocusWorkspace, setVersionFocusWorkspace] = useState(() => searchParams.get('workspace') || '')
  const [installationByKey, setInstallationByKey] = useState({})
  const [includeAliases, setIncludeAliases] = useState(false)

  const credentials = useCredentialStore((s) => s.credentials)
  const loadCredentials = useCredentialStore((s) => s.load)

  useEffect(() => {
    loadCredentials().catch(() => {})
  }, [loadCredentials])

  useEffect(() => {
    setLoading(true)
    setError(null)
    api
      .listConnectors({ includeAliases })
      .then((res) => {
        const list = Array.isArray(res) ? res : (res && res.data) || []
        setConnectors(list)
      })
      .catch((err) => {
        setError(err.message || 'Failed to load connectors.')
      })
      .finally(() => setLoading(false))
  }, [includeAliases])

  useEffect(() => {
    const tab = searchParams.get('tab')
    if (tab && ['marketplace', 'coverage', 'mcp', 'versions'].includes(tab)) {
      setMainTab(tab)
    }
    const conn = searchParams.get('connector')
    if (conn) setVersionFocusKey(conn)
    const ws = searchParams.get('workspace')
    if (ws) setVersionFocusWorkspace(ws)
  }, [searchParams])

  const applyInstallations = useCallback((data) => {
    const items = Array.isArray(data?.items) ? data.items : []
    const map = {}
    for (const item of items) {
      const existing = map[item.connector_key]
      const itemUpdate = Boolean(item.user_update_available && !item.update_deferred)
      const existingUpdate = Boolean(existing?.user_update_available && !existing?.update_deferred)
      if (!existing || (itemUpdate && !existingUpdate)) {
        map[item.connector_key] = item
      }
    }
    setInstallationByKey(map)
    setVersionUpdateCount(Number(data?.update_count || 0))
  }, [])

  const loadInstallations = useCallback(async (isActive = () => true) => {
    try {
      const data = await api.listConnectorInstallations({ allWorkspaces: true, compact: true })
      if (isActive()) applyInstallations(data)
    } catch {
      // Marketplace stays usable when the installation summary is unavailable.
    }
  }, [applyInstallations])

  useEffect(() => {
    let active = true
    loadInstallations(() => active)
    const onVersionsChanged = (event) => {
      if (!active) return
      const detail = event?.detail
      if (detail?.workspaceFilter === 'all' && Array.isArray(detail?.summary?.items)) {
        applyInstallations(detail.summary)
        return
      }
      loadInstallations(() => active)
    }
    window.addEventListener('connector-versions-changed', onVersionsChanged)
    return () => {
      active = false
      window.removeEventListener('connector-versions-changed', onVersionsChanged)
    }
  }, [applyInstallations, loadInstallations])

  useEffect(() => {
    api
      .getNodeStats()
      .then((stats) => {
        if (stats && typeof stats.built_in === 'number') setNodeCount(stats.built_in)
      })
      .catch(() => {})
  }, [])

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') {
        setSelectedConnector(null)
        setOpenApiModalOpen(false)
        setPacksModalOpen(false)
      }
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  useEffect(() => {
    if (searchParams.get('focus') === 'search') {
      setTimeout(() => {
        searchInputRef.current?.focus()
        searchInputRef.current?.select()
      }, 120)
    }
  }, [searchParams])

  // Map user credential types to know which connectors have active connections
  const connectedTypes = useMemo(() => {
    const s = new Set()
    for (const c of credentials || []) {
      if (c.type) s.add(c.type.toLowerCase())
    }
    return s
  }, [credentials])

  const connectorSummary = useMemo(() => summarizeConnectors(connectors), [connectors])

  const categoryCounts = useMemo(() => {
    const counts = { all: connectors.length }
    for (const cat of CATEGORIES) {
      if (cat.id === 'all') continue
      counts[cat.id] = connectors.filter((c) => matchesCategory(c, cat.id)).length
    }
    return counts
  }, [connectors])

  // Precompute the searchable text once per connector catalog; the old path
  // rebuilt and scanned operation arrays on every keystroke.
  const searchIndex = useMemo(() => {
    const index = new Map()
    for (const connector of connectors) {
      index.set(
        connector.connector_key,
        [
          connector.display_name || '',
          connector.connector_key || '',
          connector.description || '',
          ...(Array.isArray(connector.operations) ? connector.operations : []),
        ].join(' ').toLowerCase(),
      )
    }
    return index
  }, [connectors])

  const filtered = useMemo(() => {
    let list = connectors
    if (category !== 'all') {
      list = list.filter((c) => matchesCategory(c, category))
    }
    const q = deferredSearch.trim().toLowerCase()
    if (q) {
      list = list.filter((c) => (searchIndex.get(c.connector_key) || '').includes(q))
    }
    return list
  }, [connectors, category, deferredSearch, searchIndex])

  useEffect(() => {
    setVisibleLimit(60)
  }, [category, deferredSearch, includeAliases])

  const visibleConnectors = useMemo(
    () => filtered.slice(0, visibleLimit),
    [filtered, visibleLimit],
  )

  const handleSelectConnector = (conn) => {
    setSelectedConnector(conn)
    setDetailLoading(true)
    setTrustDetail(null)
    setVersionDetail(null)
    Promise.allSettled([
      api.getConnector(conn.connector_key),
      api.connectorTrust(conn.connector_key),
      api.connectorVersions(conn.connector_key),
    ])
      .then(([detailResult, trustResult, versionResult]) => {
        setFullDetail(detailResult.status === 'fulfilled' ? detailResult.value : null)
        setTrustDetail(trustResult.status === 'fulfilled' ? trustResult.value : null)
        setVersionDetail(versionResult.status === 'fulfilled' ? versionResult.value : null)
      })
      .finally(() => setDetailLoading(false))
  }

  const openConnectorVersions = (connector, installationOverride = null) => {
    const key = connector?.connector_key || connector?.id || ''
    if (!key) return
    const installed = installationOverride || installationByKey[key]
    const params = new URLSearchParams({ tab: 'versions', connector: key })
    if (installed?.workspace_id) params.set('workspace', installed.workspace_id)
    navigate(`/integrations?${params.toString()}`)
  }

  const selectedInstalled = selectedConnector
    ? installationByKey[selectedConnector.connector_key] || null
    : null

  const isConnected = (conn) => {
    const key = (conn.connector_key || '').toLowerCase()
    if (connectedTypes.has(key)) return true
    if (conn.credential_types && Array.isArray(conn.credential_types)) {
      return conn.credential_types.some((ct) => connectedTypes.has(ct.toLowerCase()))
    }
    return false
  }

  return (
    <div className="page integrations-page" style={{ padding: '1.5rem', maxWidth: 1400, margin: '0 auto' }}>
      <PageHeader
        title="Integrations & Marketplace"
        description={
          loading
            ? 'Loading connector catalog…'
            : `${connectorSummaryText(connectorSummary)} ${
                connectorSummary.catalogOnly
                  ? 'Catalog-only entries require an explicit endpoint URL.'
                  : 'All visible product connectors are native or native aliases.'
              }`
        }
        actions={
          <div style={{ display: 'flex', gap: '0.75rem' }}>
            <button
              className="ghost"
              onClick={() => setPacksModalOpen(true)}
              style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z" />
                <path d="m3.3 7 8.7 5 8.7-5" />
                <path d="M12 22V12" />
              </svg>
              Connector Packs
            </button>
            <button
              className="ghost"
              onClick={() => setOpenApiModalOpen(true)}
              style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                <polyline points="17 8 12 3 7 8" />
                <line x1="12" y1="3" x2="12" y2="15" />
              </svg>
              Import OpenAPI / Swagger
            </button>
            <button
              className="primary"
              onClick={() => navigate('/credentials')}
              style={{ display: 'flex', alignItems: 'center', gap: '0.5rem' }}
            >
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M21 2l-2 2m-1.5 1.5L14 9l-3-3 2.5-2.5a2.12 2.12 0 0 1 3 0l4.5 4.5" />
                <path d="M15.5 10.5L8 18l-3-1-1 3 3 1 1-3 7.5-7.5" />
              </svg>
              Manage Credentials
            </button>
          </div>
        }
      />

      {!loading && !error && (
        <div
          style={{
            display: 'flex',
            flexWrap: 'wrap',
            gap: '0.5rem',
            marginTop: '0.9rem',
            fontSize: '12px',
            color: 'var(--text-muted)',
          }}
        >
          <span className="badge" style={{ padding: '3px 8px', borderRadius: 6 }} title="Visible canonical connectors. The full registry also contains hidden compatibility, deprecated, and internal entries.">
            {connectorSummary.total} visible connectors
          </span>
          {nodeCount > 0 && (
            <span className="badge" style={{ padding: '3px 8px', borderRadius: 6, color: '#34d399' }}>
              {nodeCount} built-in nodes
            </span>
          )}
          <span className="badge" style={{ padding: '3px 8px', borderRadius: 6, color: '#60a5fa' }}>
            {connectorSummary.native} native
          </span>
          {connectorSummary.nativeAliases > 0 && (
            <span className="badge" style={{ padding: '3px 8px', borderRadius: 6, color: '#22d3ee' }}>
              {connectorSummary.nativeAliases} native aliases
            </span>
          )}
          {connectorSummary.generated > 0 && (
            <span className="badge" style={{ padding: '3px 8px', borderRadius: 6, color: '#a78bfa' }}>
              {connectorSummary.generated} generated
            </span>
          )}
          {connectorSummary.catalogOnly > 0 && (
            <span className="badge" style={{ padding: '3px 8px', borderRadius: 6, color: '#fbbf24' }} title="Visible product catalog-only connectors. A hidden internal test fixture is not shown.">
              {connectorSummary.catalogOnly} visible catalog-only
            </span>
          )}
          {versionUpdateCount > 0 && (
            <button
              type="button"
              className="connector-update-summary"
              onClick={() => setMainTab('versions')}
              title="Review available connector updates"
            >
              {versionUpdateCount} update{versionUpdateCount === 1 ? '' : 's'} available
              <span aria-hidden="true">→</span>
            </button>
          )}
        </div>
      )}

      {/* Primary View Switcher */}
      <Tabs
        className="f-tabs integrations-page-tabs"
        ariaLabel="Integration views"
        value={mainTab}
        onChange={setMainTab}
        tabs={[
          {
            id: 'marketplace',
            label: `Connector Entries (${connectorSummary.total})`,
            icon: (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="2" y="2" width="20" height="8" rx="2" ry="2" />
                <rect x="2" y="14" width="20" height="8" rx="2" ry="2" />
                <line x1="6" y1="6" x2="6.01" y2="6" />
                <line x1="6" y1="18" x2="6.01" y2="18" />
              </svg>
            ),
          },
          {
            id: 'versions',
            label: `Version Management${versionUpdateCount > 0 ? ` (${versionUpdateCount} update${versionUpdateCount === 1 ? '' : 's'})` : ''}`,
            icon: (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M3 12a9 9 0 0 1 15-6.7L21 8" />
                <path d="M21 3v5h-5" />
                <path d="M21 12a9 9 0 0 1-15 6.7L3 16" />
                <path d="M3 21v-5h5" />
              </svg>
            ),
          },
          {
            id: 'coverage',
            label: 'Enterprise Coverage Matrix',
            icon: (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="20" x2="18" y2="10" />
                <line x1="12" y1="20" x2="12" y2="4" />
                <line x1="6" y1="20" x2="6" y2="14" />
              </svg>
            ),
          },
          {
            id: 'mcp',
            label: 'MCP Servers',
            icon: (
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <rect x="3" y="4" width="18" height="6" rx="2" />
                <rect x="3" y="14" width="18" height="6" rx="2" />
                <line x1="7" y1="7" x2="7.01" y2="7" />
                <line x1="7" y1="17" x2="7.01" y2="17" />
              </svg>
            ),
          },
        ]}
      />

      {mainTab === 'versions' ? (
        <div style={{ marginTop: '1.5rem' }}>
          <ConnectorVersionManager
            initialConnectorKey={versionFocusKey}
            initialWorkspaceId={versionFocusWorkspace}
            onUpdateCountChange={(count) => {
              setVersionUpdateCount(count)
            }}
          />
        </div>
      ) : mainTab === 'coverage' ? (
        <CoverageDashboard connectorStats={connectorSummary} />
      ) : mainTab === 'mcp' ? (
        <MCPServersPanel />
      ) : (
        <>
          {/* Filter Toolbar */}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '1rem', alignItems: 'center', margin: '1.5rem 0' }}>
        <div className="marketplace-search" style={{ flex: '1 1 320px', minWidth: 260 }}>
          <input
            ref={searchInputRef}
            type="search"
            className="input marketplace-search-input"
            placeholder="Search by name, action, or provider (e.g. Salesforce, Slack, Postgres)..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            style={{ width: '100%', padding: '0.65rem 1rem', borderRadius: 8 }}
          />
        </div>
        <label
          style={{
            display: 'inline-flex',
            flexDirection: 'row',
            alignItems: 'center',
            gap: 6,
            fontSize: 12,
            color: 'var(--text-muted)',
            whiteSpace: 'nowrap',
            cursor: 'pointer',
          }}
          title="Compatibility aliases resolve to the same native connector; enable to inspect them."
        >
          <input
            type="checkbox"
            checked={includeAliases}
            onChange={(e) => setIncludeAliases(e.target.checked)}
          />
          Include compatibility aliases
        </label>
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '0.4rem' }}>
          {CATEGORIES.map((cat) => (
            <button
              key={cat.id}
              onClick={() => setCategory(cat.id)}
              className={category === cat.id ? 'primary' : 'ghost'}
              style={{
                fontSize: '12px',
                padding: '0.4rem 0.8rem',
                borderRadius: '20px',
                transition: 'all 0.15s ease',
              }}
            >
              {cat.label}
              {categoryCounts[cat.id] !== undefined && (
                <span
                  style={{
                    marginLeft: '6px',
                    opacity: category === cat.id ? 0.9 : 0.6,
                    fontSize: '11px',
                    fontWeight: 500,
                  }}
                >
                  ({categoryCounts[cat.id]})
                </span>
              )}
            </button>
          ))}
        </div>
      </div>

      {/* Loading & Error States */}
      {loading && <LoadingSkeleton lines={8} />}
      {error && (
        <div className="card" style={{ padding: '2rem', textAlign: 'center', borderColor: '#ef4444' }}>
          <p style={{ color: '#ef4444', fontWeight: 600 }}>{error}</p>
          <button className="ghost" onClick={() => window.location.reload()} style={{ marginTop: '1rem' }}>
            Retry Loading
          </button>
        </div>
      )}

      {/* Empty State */}
      {!loading && !error && filtered.length === 0 && (
        <EmptyState
          title="No integrations matched your query"
          message="Try searching for another service or import any custom REST API using our OpenAPI importer."
          actionLabel="Import Custom API"
          onAction={() => setOpenApiModalOpen(true)}
        />
      )}

      {/* Grid of Connectors */}
      {!loading && !error && filtered.length > 0 && (
        <div className="connector-grid">
          {visibleConnectors.map((conn) => {
            const connected = isConnected(conn)
            const installed = installationByKey[conn.connector_key]
            const isAlias = ['native_alias', 'native_trigger'].includes(conn.metadata?.implementation)
            const opCount = Array.isArray(conn.operations) ? conn.operations.length : 0
            const trigCount = Array.isArray(conn.triggers) ? conn.triggers.length : 0
            const certification = conn.certification?.certification
              ? String(conn.certification.certification)
              : ''
            const certificationTone = certification.includes('LIVE')
              ? 'is-live'
              : certification.includes('CONTRACT')
                ? 'is-contract'
                : 'is-mock'
            return (
              <div
                key={conn.connector_key}
                className="card connector-card"
                onClick={() => handleSelectConnector(conn)}
                role="button"
                tabIndex={0}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    handleSelectConnector(conn)
                  }
                }}
              >
                <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', marginBottom: '0.75rem' }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: '0.75rem' }}>
                    <div className="connector-icon-shell connector-icon-shell--card">
                      <NodeIcon type={conn.connector_key} name={conn.display_name} icon={conn.icon} size={38} />
                    </div>
                    <div>
                      <h3 style={{ margin: 0, fontSize: '15px', fontWeight: 600, color: '#f8fafc' }}>
                        {conn.display_name}
                      </h3>
                      <span style={{ fontSize: '11px', color: '#94a3b8', textTransform: 'capitalize' }}>
                        {conn.category || 'General'}
                      </span>
                    </div>
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-end', gap: '4px' }}>
                    {connected && (
                      <span
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: 'rgba(16, 185, 129, 0.15)',
                          color: '#34d399',
                          border: '1px solid rgba(16, 185, 129, 0.3)',
                          fontWeight: 600,
                        }}
                      >
                        Connected
                      </span>
                    )}
                    {!connected && isAlias && (
                      <span
                        title="Compatibility alias: resolves to the same native connector."
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: 'rgba(34, 211, 238, 0.12)',
                          color: '#67e8f9',
                          border: '1px solid rgba(34, 211, 238, 0.25)',
                        }}
                      >
                        Alias
                      </span>
                    )}
                    {installed ? (
                      <span
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: installed.user_update_available && !installed.update_deferred
                            ? 'rgba(245, 158, 11, 0.1)'
                            : 'rgba(56, 189, 248, 0.1)',
                          color: installed.user_update_available && !installed.update_deferred
                            ? '#fcd34d'
                            : '#7dd3fc',
                          border: installed.user_update_available && !installed.update_deferred
                            ? '1px solid rgba(245, 158, 11, 0.28)'
                            : '1px solid rgba(56, 189, 248, 0.22)',
                        }}
                        title={`Installed version in ${installed.workspace_name || 'this workspace'}: v${installed.current_version}`}
                      >
                        v{installed.current_version}
                      </span>
                    ) : !connected && !isAlias ? (
                      <span
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: 'rgba(148, 163, 184, 0.1)',
                          color: '#94a3b8',
                        }}
                        title="Latest published version"
                      >
                        v{conn.connector_version || '1.0'}
                      </span>
                    ) : null}
                    {installed?.user_update_available && !installed?.update_deferred && (
                      <button
                        type="button"
                        className="connector-card-update"
                        title={`Update available: v${installed.current_version} → v${installed.latest_active_version || installed.latest_version}. Open version management.`}
                        onClick={(event) => {
                          event.stopPropagation()
                          openConnectorVersions(conn, installed)
                        }}
                        onKeyDown={(event) => event.stopPropagation()}
                      >
                        Update v{installed.latest_active_version || installed.latest_version}
                      </button>
                    )}
                    {installed?.deprecated && (
                      <span
                        title={installed.deprecation_message || 'Deprecated connector version'}
                        style={{
                          fontSize: '11px',
                          padding: '2px 8px',
                          borderRadius: '12px',
                          background: 'rgba(239, 68, 68, 0.14)',
                          color: '#f87171',
                          border: '1px solid rgba(239, 68, 68, 0.3)',
                          fontWeight: 600,
                        }}
                      >
                        {installed.end_of_life ? 'End of life' : 'Deprecated'}
                      </span>
                    )}
                  </div>
                </div>

                <p
                  style={{
                    fontSize: '13px',
                    color: '#94a3b8',
                    lineHeight: '1.45',
                    margin: '0 0 1rem 0',
                    flex: '1 1 auto',
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                  }}
                >
                  {conn.description || `Integrate with ${conn.display_name} to trigger workflows and run automated operations.`}
                </p>

                <div className="connector-card-footer">
                  <div className="connector-card-metrics">
                    <span className="connector-card-metric">
                      <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
                      </svg>
                      {opCount} action{opCount !== 1 ? 's' : ''}
                    </span>
                    {trigCount > 0 && (
                      <span className="connector-card-metric">
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="22 12 16 12 14 15 10 15 8 12 2 12" />
                          <path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
                        </svg>
                        {trigCount} trigger{trigCount !== 1 ? 's' : ''}
                      </span>
                    )}
                  </div>
                  <span className="connector-card-inspect">
                    Inspect <span aria-hidden="true">→</span>
                  </span>
                  {certification && (
                    <span
                      className={`connector-card-cert ${certificationTone}`}
                      title="Implementation evidence level, not vendor certification"
                    >
                      {certification.replaceAll('_', ' ')}
                    </span>
                  )}
                </div>
              </div>
            )
          })}
        </div>
      )}
      {!loading && !error && filtered.length > visibleConnectors.length && (
        <div style={{ display: 'flex', justifyContent: 'center', marginTop: '1.25rem' }}>
          <button
            type="button"
            className="ghost"
            onClick={() => setVisibleLimit((value) => value + 60)}
          >
            Show more ({filtered.length - visibleConnectors.length})
          </button>
        </div>
      )}
        </>
      )}

      {/* Detail Modal / Drawer */}
      {selectedConnector && createPortal(
        <div
          className="modal-overlay"
          onClick={() => setSelectedConnector(null)}
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.75)',
            backdropFilter: 'blur(8px)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            zIndex: 99999,
            padding: '1.5rem',
          }}
        >
          <div
            className="card connector-drawer"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: '100%',
              maxWidth: 720,
              maxHeight: '85vh',
              overflowY: 'auto',
              borderRadius: 12,
              padding: '2rem',
              background: '#0d0e12',
              border: '1px solid rgba(255, 255, 255, 0.12)',
              boxShadow: '0 25px 50px -12px rgba(0, 0, 0, 0.7)',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '1.5rem' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: '1rem' }}>
                <div className="connector-icon-shell connector-icon-shell--detail">
                  <NodeIcon type={selectedConnector.connector_key} name={selectedConnector.display_name} icon={selectedConnector.icon} size={44} />
                </div>
                <div>
                  <h2 style={{ margin: 0, fontSize: '20px', fontWeight: 700, color: '#f8fafc' }}>
                    {selectedConnector.display_name}
                  </h2>
                  <div style={{ display: 'flex', gap: '0.5rem', marginTop: '0.25rem', alignItems: 'center' }}>
                    <span style={{ fontSize: '12px', color: '#94a3b8', textTransform: 'capitalize' }}>
                      {selectedConnector.category}
                    </span>
                    <span style={{ color: '#475569' }}>•</span>
                    <span style={{ fontSize: '12px', color: '#38bdf8' }} title={selectedInstalled ? 'Current installation version' : 'Latest published version'}>
                      v{selectedInstalled?.current_version || selectedConnector.connector_version || '1.0'}
                    </span>
                    <span style={{ color: '#475569' }}>•</span>
                    <span style={{ fontSize: '12px', color: '#10b981' }}>{selectedConnector.lifecycle_status || 'Production'}</span>
                  </div>
                </div>
              </div>
              <button className="ghost drawer-close" onClick={() => setSelectedConnector(null)} style={{ padding: '0.4rem 0.6rem', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>

            <p style={{ fontSize: '14px', color: '#cbd5e1', lineHeight: '1.6', marginBottom: '1.5rem' }}>
              {selectedConnector.description ||
                `Connect Flowsmith to ${selectedConnector.display_name} to execute authenticated actions, automate tasks, and listen for events in real time.`}
            </p>

            {selectedInstalled?.user_update_available && !selectedInstalled?.update_deferred && (
              <div className="connector-update-banner" role="status">
                <div className="connector-update-banner-copy">
                  <strong>
                    Update available: v{selectedInstalled.current_version} → v{selectedInstalled.latest_active_version || selectedInstalled.latest_version}
                  </strong>
                  <span>
                    {selectedInstalled.workspace_name ? `${selectedInstalled.workspace_name} · ` : ''}
                    Existing workflow pins keep working until you choose to upgrade.
                  </span>
                </div>
                <button
                  type="button"
                  className="primary"
                  onClick={() => {
                    const connector = selectedConnector
                    const installation = selectedInstalled
                    setSelectedConnector(null)
                    openConnectorVersions(connector, installation)
                  }}
                >
                  Review update
                </button>
              </div>
            )}

            <div style={{ display: 'flex', gap: '0.75rem', marginBottom: '1.75rem' }}>
              {(selectedConnector.credential_types || []).length > 0 && (
                <button
                  className="primary"
                  onClick={() => {
                    const typeKey = selectedConnector.connector_key || selectedConnector.id
                    setSelectedConnector(null)
                    navigate(`/credentials?type=${encodeURIComponent(typeKey)}`)
                  }}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: '0.5rem' }}
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M21 2l-2 2m-1.5 1.5L14 9l-3-3 2.5-2.5a2.12 2.12 0 0 1 3 0l4.5 4.5" />
                    <path d="M15.5 10.5L8 18l-3-1-1 3 3 1 1-3 7.5-7.5" />
                  </svg>
                  Configure Credentials
                </button>
              )}
              <button
                className="ghost"
                onClick={() => {
                  const connector = selectedConnector
                  const installation = selectedInstalled
                  setSelectedConnector(null)
                  openConnectorVersions(connector, installation)
                }}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '0.5rem',
                  ...(selectedInstalled?.user_update_available && !selectedInstalled?.update_deferred
                    ? { borderColor: 'rgba(245, 158, 11, 0.45)', color: '#fbbf24' }
                    : {}),
                }}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M3 12a9 9 0 0 1 15-6.7L21 8" />
                  <path d="M21 3v5h-5" />
                  <path d="M21 12a9 9 0 0 1-15 6.7L3 16" />
                  <path d="M3 21v-5h5" />
                </svg>
                {selectedInstalled?.user_update_available && !selectedInstalled?.update_deferred
                  ? 'Review Update'
                  : 'Manage Versions'}
              </button>
              <button
                className="ghost"
                onClick={() => {
                  setSelectedConnector(null)
                  navigate('/workflows')
                }}
                style={{ display: 'inline-flex', alignItems: 'center', gap: '0.5rem' }}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
                </svg>
                Use in Workflow
              </button>
            </div>

            {detailLoading ? (
              <LoadingSkeleton lines={4} />
            ) : (
              <div>
                {trustDetail && (
                  <div style={{ marginBottom: '1.5rem', padding: '1rem', border: '1px solid rgba(255,255,255,0.08)', borderRadius: 10, background: 'rgba(255,255,255,0.025)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: 12, alignItems: 'center', flexWrap: 'wrap', marginBottom: 10 }}>
                      <h4 style={{ fontSize: '14px', textTransform: 'uppercase', letterSpacing: '0.05em', color: '#94a3b8', margin: 0 }}>
                        Trust &amp; certification
                      </h4>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <span className="badge" title="Implementation evidence level, not vendor certification">
                          {String(trustDetail.certification?.state || 'STATIC_VALIDATED').replaceAll('_', ' ')}
                        </span>
                        <span className="badge" style={{ color: trustDetail.probe_supported ? '#34d399' : '#f59e0b' }}>
                          {trustDetail.probe_supported ? 'Live probe available' : 'Schema-only probe'}
                        </span>
                        <span className="badge">{trustDetail.operations} ops · {trustDetail.triggers} triggers</span>
                      </div>
                    </div>
                    <p className="hint" style={{ margin: '0 0 10px', fontSize: 12 }}>
                      {trustDetail.claim}
                    </p>
                    <div style={{ display: 'grid', gap: 5, fontSize: 12, color: '#cbd5e1' }}>
                      <div><strong>Lifecycle:</strong> {trustDetail.lifecycle} · <strong>Version:</strong> {trustDetail.version}</div>
                      <div>
                        <strong>Live evidence:</strong>{' '}
                        {trustDetail.live_evidence?.status
                          ? `${trustDetail.live_evidence.status}${trustDetail.live_evidence.checked_at ? ` · ${new Date(trustDetail.live_evidence.checked_at).toLocaleString()}` : ''}`
                          : 'None recorded'}
                      </div>
                      {trustDetail.live_evidence?.message && (() => {
                        const evidenceStatus = String(trustDetail.live_evidence.status || '').toUpperCase()
                        const evidenceOk = evidenceStatus.includes('SUCCESS') || evidenceStatus.includes('PASS')
                        return (
                          <div style={{ color: evidenceOk ? '#34d399' : '#f87171', lineHeight: 1.5 }}>
                            {trustDetail.live_evidence.message}
                          </div>
                        )
                      })()}
                      {trustDetail.credential_types?.length > 0 && (
                        <div>
                          <strong>Credentials:</strong>{' '}
                          {trustDetail.credential_types.map((ct) => (
                            <span key={ct.type} style={{ marginRight: 8 }}>
                              {ct.display_name || ct.type}
                              {ct.required?.length ? ` (${ct.required.join(', ')})` : ''}
                              {ct.ui?.scopes?.length ? ` · ${ct.ui.scopes.length} scopes` : ''}
                            </span>
                          ))}
                        </div>
                      )}
                      {versionDetail?.versions?.length > 0 && (
                        <div>
                          <strong>Version artifacts:</strong>{' '}
                          {versionDetail.versions.map((version) => (
                            <span key={version.version} className="badge" style={{ marginRight: 6, color: version.executable ? '#34d399' : '#f59e0b' }} title={version.has_source ? 'Source retained' : 'Definition only'}>
                              {version.version} {version.executable ? '✓' : '⚠'}
                            </span>
                          ))}
                        </div>
                      )}
                    </div>
                  </div>
                )}

                <h4 style={{ fontSize: '14px', textTransform: 'uppercase', letterSpacing: '0.05em', color: '#94a3b8', marginBottom: '0.75rem' }}>
                  Supported Actions ({Object.keys((fullDetail && fullDetail.operations) || selectedConnector.operations || {}).length})
                </h4>
                <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem', marginBottom: '1.5rem' }}>
                  {Object.entries((fullDetail && fullDetail.operations) || {}).length > 0 ? (
                    Object.entries(fullDetail.operations).map(([k, op]) => (
                      <div
                        key={k}
                        style={{
                          padding: '0.75rem 1rem',
                          background: 'rgba(255, 255, 255, 0.03)',
                          borderRadius: 8,
                          border: '1px solid rgba(255, 255, 255, 0.06)',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span style={{ fontWeight: 600, color: '#f1f5f9', fontSize: '13px' }}>
                            {op.display_name || k}
                          </span>
                          <span style={{ fontSize: '11px', color: '#64748b', fontFamily: 'monospace' }}>{k}</span>
                        </div>
                        {op.description && (
                          <p style={{ margin: '0.25rem 0 0 0', fontSize: '12px', color: '#94a3b8' }}>{op.description}</p>
                        )}
                      </div>
                    ))
                  ) : (
                    (Array.isArray(selectedConnector.operations) ? selectedConnector.operations : []).map((op) => (
                      <div
                        key={op}
                        style={{
                          padding: '0.5rem 1rem',
                          background: 'rgba(255, 255, 255, 0.03)',
                          borderRadius: 6,
                          fontSize: '13px',
                          color: '#e2e8f0',
                          display: 'flex',
                          alignItems: 'center',
                          gap: '6px',
                        }}
                      >
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.6 }}>
                          <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
                        </svg>
                        {op}
                      </div>
                    ))
                  )}
                </div>

                {Array.isArray(selectedConnector.triggers) && selectedConnector.triggers.length > 0 && (
                  <div>
                    <h4 style={{ fontSize: '14px', textTransform: 'uppercase', letterSpacing: '0.05em', color: '#94a3b8', marginBottom: '0.75rem' }}>
                      Supported Triggers ({selectedConnector.triggers.length})
                    </h4>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '0.5rem' }}>
                      {selectedConnector.triggers.map((trig) => (
                        <div
                          key={trig}
                          style={{
                            padding: '0.5rem 1rem',
                            background: 'rgba(255, 255, 255, 0.03)',
                            borderRadius: 6,
                            fontSize: '13px',
                            color: '#e2e8f0',
                            display: 'flex',
                            alignItems: 'center',
                            gap: '6px',
                          }}
                        >
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ opacity: 0.6 }}>
                            <polyline points="22 12 16 12 14 15 10 15 8 12 2 12" />
                            <path d="M5.45 5.11L2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" />
                          </svg>
                          {trig}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </div>
        </div>,
        document.body
      )}

      {/* OpenAPI Importer Modal */}
      {openApiModalOpen && (
        <OpenApiImportModal
          isOpen={openApiModalOpen}
          onClose={() => setOpenApiModalOpen(false)}
          onImportSuccess={() => {
            api.listConnectors({ includeAliases }).then((res) => setConnectors(Array.isArray(res) ? res : (res && res.data) || []))
            api.listNodes().then((nodes) => {
              if (Array.isArray(nodes)) useWorkflowStore.setState({ catalog: nodes })
            }).catch(() => {})
          }}
        />
      )}

      {packsModalOpen && (
        <ConnectorPacksModal
          isOpen={packsModalOpen}
          onClose={() => setPacksModalOpen(false)}
          onInstalled={() => {
            api.listConnectors({ includeAliases }).then((res) => setConnectors(Array.isArray(res) ? res : (res && res.data) || []))
            api.listNodes().then((nodes) => {
              if (Array.isArray(nodes)) useWorkflowStore.setState({ catalog: nodes })
            }).catch(() => {})
          }}
        />
      )}
    </div>
  )
}
