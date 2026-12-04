import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate, useParams, useSearchParams } from 'react-router-dom'

import { api } from '../api'
import PageHeader from '../components/shared/PageHeader'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import EmptyState from '../components/shared/EmptyState'
import './ExecutionTransactionsPage.css'

function fmtTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
  })
}

function fmtRowTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
  })
}

function fmtDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return '—'
  const value = Number(ms)
  if (value < 1000) return `${Math.round(value)}ms`
  if (value < 60_000) return `${(value / 1000).toFixed(2)}s`
  return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
}

function shortUrl(value) {
  if (!value) return '—'
  try {
    const url = new URL(value)
    return `${url.host}${url.pathname.length > 52 ? `${url.pathname.slice(0, 52)}…` : url.pathname}`
  } catch {
    return String(value).slice(0, 58)
  }
}

export default function ExecutionTransactionsPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const queryNode = params.get('node') || ''

  const [items, setItems] = useState([])
  const [meta, setMeta] = useState({ page: 1, pageSize: 50, total: 0, execution: null })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [search, setSearch] = useState('')
  const [debouncedSearch, setDebouncedSearch] = useState('')
  const [page, setPage] = useState(1)
  const [nodeFilter, setNodeFilter] = useState(queryNode)
  const autoSelectedRef = useRef(false)

  useEffect(() => {
    autoSelectedRef.current = false
    setNodeFilter(queryNode)
    setPage(1)
  }, [id, queryNode])

  useEffect(() => {
    const timer = setTimeout(() => setDebouncedSearch(search.trim()), 300)
    return () => clearTimeout(timer)
  }, [search])

  useEffect(() => {
    setPage(1)
  }, [debouncedSearch, nodeFilter])

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    api
      .getExecutionTransactions(id, {
        page,
        pageSize: 50,
        search: debouncedSearch || undefined,
        nodeId: nodeFilter || undefined,
      })
      .then((res) => {
        if (!active) return
        const nextMeta = res?.meta || { page, pageSize: 50, total: 0, execution: null, nodes: [] }
        setItems(Array.isArray(res?.data) ? res.data : [])
        setMeta(nextMeta)
        // Default to the busiest node: for a loop body that is the per-item
        // processor (e.g. Salesforce Delete), not OAuth/query setup calls.
        if (!nodeFilter && !autoSelectedRef.current && nextMeta.nodes?.length) {
          autoSelectedRef.current = true
          setNodeFilter(nextMeta.nodes[0].node_id)
        }
      })
      .catch((err) => {
        if (active) setError(err.message || 'Could not load execution transactions.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [id, page, debouncedSearch, nodeFilter])

  const execution = meta.execution
  const totalPages = Math.max(1, Math.ceil((meta.total || 0) / (meta.pageSize || 50)))
  const rangeStart = meta.total ? (meta.page - 1) * meta.pageSize + 1 : 0
  const rangeEnd = Math.min(meta.page * meta.pageSize, meta.total)

  const description = useMemo(() => {
    if (!execution) return 'Item-level API transactions for this execution.'
    return `${execution.workflow_id} · ${execution.status} · started ${fmtTime(execution.started_at)} · ${meta.total.toLocaleString()} transaction${meta.total === 1 ? '' : 's'}`
  }, [execution, meta.total])

  return (
    <div className="page exec-txn-page">
      <PageHeader
        title="Execution Transactions"
        description={description}
        breadcrumbs={[
          { label: 'Executions', href: '/executions' },
          { label: id },
          { label: 'Transactions' },
        ]}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button className="ghost" onClick={() => navigate('/executions')}>
              ← Back to Executions
            </button>
            <button className="ghost" onClick={() => navigate(`/executions/${id}`)}>
              Execution Overview
            </button>
          </div>
        }
      />

      <div className="exec-txn-toolbar">
        <div className="exec-txn-search">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <input
            type="search"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder="Search transactions by node, method, endpoint…"
            aria-label="Search execution transactions"
          />
        </div>
        <div className="exec-txn-toolbar-right">
          <select
            className="exec-txn-node-filter"
            value={nodeFilter}
            onChange={(e) => setNodeFilter(e.target.value)}
            aria-label="Filter by node"
          >
            <option value="">All nodes</option>
            {(meta.nodes || []).map((node) => (
              <option key={node.node_id} value={node.node_id}>
                {node.node_name} ({node.count.toLocaleString()})
              </option>
            ))}
          </select>
          <span className="exec-txn-count">
            {meta.total.toLocaleString()} transaction{meta.total === 1 ? '' : 's'}
          </span>
        </div>
      </div>

      {error && <div className="banner-inline err">{error}</div>}

      {loading ? (
        <LoadingSkeleton rows={8} />
      ) : items.length === 0 ? (
        <EmptyState
          icon="workflows"
          title={debouncedSearch ? 'No matching transactions' : 'No item-level transactions recorded'}
          description={
            debouncedSearch
              ? `No transaction matches “${debouncedSearch}”.`
              : 'This execution did not capture outbound API requests. Open the execution overview to inspect its step traces.'
          }
          action={
            debouncedSearch ? (
              <button className="ghost" onClick={() => setSearch('')}>Clear search</button>
            ) : (
              <button className="ghost" onClick={() => navigate(`/executions/${id}`)}>Open Execution Overview</button>
            )
          }
        />
      ) : (
        <>
          <div className="exec-txn-table-wrap">
            <table className="exec-txn-table">
              <thead>
                <tr>
                  <th style={{ width: 52 }}>#</th>
                  <th style={{ width: 165 }}>Node</th>
                  <th>Request</th>
                  <th style={{ width: 95 }}>Status</th>
                  <th style={{ width: 152 }}>Started</th>
                  <th style={{ width: 90 }}>Runtime</th>
                  <th style={{ width: 80, textAlign: 'right' }}>Actions</th>
                </tr>
              </thead>
              <tbody>
                {items.map((item) => (
                  <tr
                    key={item.id}
                    className="exec-txn-row"
                    tabIndex={0}
                    onClick={() => navigate(`/executions/${id}/transactions/${item.id}`)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter' || event.key === ' ') {
                        event.preventDefault()
                        navigate(`/executions/${id}/transactions/${item.id}`)
                      }
                    }}
                  >
                    <td className="exec-txn-number">{item.transaction_number}</td>
                    <td>
                      <div className="exec-txn-node">
                        <strong>{item.node_name || item.node_id}</strong>
                        <span>{item.node_id}</span>
                      </div>
                    </td>
                    <td>
                      <div className="exec-txn-request">
                        <span className={`exec-txn-method method-${String(item.http_method || 'GET').toLowerCase()}`}>
                          {item.http_method || 'HTTP'}
                        </span>
                        <span className="exec-txn-url" title={item.endpoint_url}>{shortUrl(item.endpoint_url)}</span>
                        {item.http_status_code != null && (
                          <span className={`exec-txn-http status-${item.http_status_code < 400 ? 'success' : 'failed'}`}>
                            {item.http_status_code}
                          </span>
                        )}
                      </div>
                    </td>
                    <td>
                      <span className={`exec-txn-status status-${item.status || 'unknown'}`}>
                        <span className="exec-txn-dot" />
                        {item.status === 'failed' ? 'Failed' : 'Success'}
                      </span>
                    </td>
                    <td className="exec-txn-time" title={item.created_at ? new Date(item.created_at).toLocaleString() : ''}>
                      {fmtRowTime(item.created_at)}
                    </td>
                    <td className="exec-txn-runtime">{fmtDuration(item.duration_ms)}</td>
                    <td style={{ textAlign: 'right' }}>
                      <button
                        type="button"
                        className="exec-txn-view"
                        title="View request and response"
                        aria-label={`View transaction ${item.transaction_number}`}
                        onClick={(event) => {
                          event.stopPropagation()
                          navigate(`/executions/${id}/transactions/${item.id}`)
                        }}
                      >
                        View
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="exec-txn-pagination">
            <span>
              Showing {rangeStart.toLocaleString()}–{rangeEnd.toLocaleString()} of {meta.total.toLocaleString()}
            </span>
            <div>
              <button className="ghost" disabled={meta.page <= 1 || loading} onClick={() => setPage((p) => Math.max(1, p - 1))}>
                ← Prev
              </button>
              <span>Page {meta.page} of {totalPages}</span>
              <button className="ghost" disabled={meta.page >= totalPages || loading} onClick={() => setPage((p) => p + 1)}>
                Next →
              </button>
            </div>
          </div>
        </>
      )}
    </div>
  )
}
