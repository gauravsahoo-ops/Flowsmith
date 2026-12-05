import { useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'

import { api } from '../api'
import JsonTree from './JsonTree'
import { NodeIcon } from './NodeIcons'
import LoadingSkeleton from './shared/LoadingSkeleton'
import { useWorkflowStore } from '../stores/workflowStore'
import { findPreviewTruncation, isTruncationMarker } from '../utils/preview'
import './ExecutionTransaction.css'

function relativeTime(value) {
  if (!value) return 'Unknown time'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return 'Unknown time'
  const seconds = Math.max(0, Math.floor((Date.now() - date.getTime()) / 1000))
  if (seconds < 60) return 'Just now'
  const minutes = Math.floor(seconds / 60)
  if (minutes < 60) return `${minutes} minute${minutes === 1 ? '' : 's'} ago`
  const hours = Math.floor(minutes / 60)
  if (hours < 24) return `${hours} hour${hours === 1 ? '' : 's'} ago`
  const days = Math.floor(hours / 24)
  if (days < 7) return `${days} day${days === 1 ? '' : 's'} ago`
  return date.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    year: date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function formatDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return '—'
  const value = Number(ms)
  if (value < 1000) return `${Math.round(value)}ms`
  if (value < 60_000) return `${(value / 1000).toFixed(2)}s`
  return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
}

function statusLabel(status) {
  if (!status) return 'Unknown'
  return String(status).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

function formatHeaderValue(value) {
  if (value == null) return ''
  return typeof value === 'string' ? value : JSON.stringify(value)
}

function buildRequestText(request) {
  const lines = [`${request.http_method || 'GET'} ${request.endpoint_url || ''} HTTP/1.1`]
  for (const [key, value] of Object.entries(request.request_headers || {})) {
    lines.push(`${key}: ${formatHeaderValue(value)}`)
  }
  return lines.join('\n')
}

function shortUrl(value) {
  if (!value) return '—'
  try {
    const url = new URL(value)
    return `${url.host}${url.pathname.length > 55 ? `${url.pathname.slice(0, 55)}…` : url.pathname}`
  } catch {
    return String(value).slice(0, 60)
  }
}

function configuredRequestLine(params) {
  if (!params) return null
  const method = String(params.method || params.httpMethod || 'GET').toUpperCase()
  const url = params.download_url || params.url || params.endpoint_url
  return url ? `${method} ${url} HTTP/1.1` : null
}

function ViewTabs({ value, onChange }) {
  return (
    <div className="txn-tabs" role="tablist" aria-label="Payload view">
      <button
        type="button"
        role="tab"
        aria-selected={value === 'explorer'}
        className={value === 'explorer' ? 'active' : ''}
        onClick={() => onChange('explorer')}
      >
        Explorer
      </button>
      <button
        type="button"
        role="tab"
        aria-selected={value === 'raw'}
        className={value === 'raw' ? 'active' : ''}
        onClick={() => onChange('raw')}
      >
        Raw
      </button>
    </div>
  )
}

function itemLabel(item) {
  if (item == null) return '—'
  if (typeof item !== 'object') return String(item)
  return (
    item.Id ||
    item.id ||
    item.name ||
    item.Name ||
    item.title ||
    item.email ||
    JSON.stringify(item).slice(0, 72)
  )
}

function LoopItemsList({ items, total }) {
  const totalCount = total ?? items.length
  const showGap = totalCount > 8
  const head = showGap ? items.slice(0, 5) : items
  const tail = showGap ? items.slice(-3) : []
  const omitted = showGap ? Math.max(0, totalCount - head.length - tail.length) : 0
  return (
    <div className="txn-loop-list">
      {head.map((item, index) => (
        <div key={`head-${index}`} className="txn-loop-item">
          <span className="txn-loop-index">#{index + 1}</span>
          <code>{itemLabel(item)}</code>
        </div>
      ))}
      {omitted > 0 && (
        <div className="txn-loop-gap">… {omitted.toLocaleString()} more items …</div>
      )}
      {tail.map((item, index) => (
        <div key={`tail-${index}`} className="txn-loop-item">
          <span className="txn-loop-index">#{totalCount - tail.length + index + 1}</span>
          <code>{itemLabel(item)}</code>
        </div>
      ))}
    </div>
  )
}

function LoopResult({ step, items, total }) {
  const count = total ?? items.length
  const first = items[0]
  return (
    <div className="txn-loop-summary">
      <div className="txn-loop-stat">
        <strong>{count.toLocaleString()}</strong> item{count === 1 ? '' : 's'} dispatched to the loop branch
      </div>
      <p className="txn-loop-explain">
        Loop Over Items runs once. The downstream step runs once per item — open that step&apos;s
        card to follow each individual request and result.
      </p>
      {first != null && (
        <div className="txn-loop-first">
          <span className="txn-loop-first-label">First item</span>
          <code>{itemLabel(first)}</code>
        </div>
      )}
      {count > 1 && (
        <details className="txn-details">
          <summary>Preview items (first 5 / last 3)</summary>
          <LoopItemsList items={items} total={count} />
        </details>
      )}
      <details className="txn-details">
        <summary>Raw loop output</summary>
        <JsonTree value={step.outputs} initialChunkLimit={1000} />
      </details>
    </div>
  )
}

function TransactionCard({ step, executionId, search, focusRequest = null }) {
  const [requestIndex, setRequestIndex] = useState(0)
  const [tab, setTab] = useState('explorer')
  const [fullOutput, setFullOutput] = useState(null)
  const [loadingFull, setLoadingFull] = useState(false)
  const [fullError, setFullError] = useState(null)
  const catalogMeta = useWorkflowStore((s) => s.catalogIndex?.get(step.node_type))
  const label = catalogMeta?.display_name || step.name || step.node_id

  useEffect(() => {
    const focused = focusRequest && focusRequest.node_id === step.node_id
    setRequestIndex(focused ? 0 : Math.max(0, (step.requests || []).length - 1))
    setTab('explorer')
    setFullOutput(null)
    setLoadingFull(false)
    setFullError(null)
  }, [executionId, step.node_id, focusRequest, step.requests])

  const baseRequests = useMemo(() => step.requests || [], [step.requests])
  const requests = useMemo(() => {
    if (!focusRequest || focusRequest.node_id !== step.node_id) return baseRequests
    const rest = baseRequests.filter((request) => request.id !== focusRequest.id)
    return [focusRequest, ...rest]
  }, [baseRequests, focusRequest, step.node_id])
  const activeRequest = requests[requestIndex] || requests[0] || null
  const responseValue = fullOutput ?? activeRequest?.response_payload ?? step.outputs ?? step.inputs ?? null
  const truncation = useMemo(() => findPreviewTruncation(responseValue), [responseValue])
  const configParams = step.parameters
  const requestCount = step.request_count ?? requests.length
  const hasRequests = requests.length > 0
  const configuredRequest = configuredRequestLine(configParams)
  const hasRequestSection = hasRequests || Boolean(configuredRequest)
  const failed = step.status === 'failed' || step.status === 'error'
  const isLoop = ['loop', 'loop_over_items', 'loop_while'].includes(step.node_type)
  const loopSource = step.outputs?.loop || step.outputs?.done || step.outputs?.main || []
  const loopItems = Array.isArray(loopSource)
    ? loopSource.filter((item) => !isTruncationMarker(item))
    : []
  const loopTotal = (Array.isArray(loopSource) ? findPreviewTruncation(loopSource)?.total : null) ?? loopItems.length

  async function loadFullOutput() {
    if (loadingFull) return
    setLoadingFull(true)
    setFullError(null)
    try {
      const result = await api.getExecutionNodeOutput(executionId, step.node_id)
      setFullOutput(result?.output ?? result)
    } catch (err) {
      setFullError(err.message || 'Could not load the complete output.')
    } finally {
      setLoadingFull(false)
    }
  }

  return (
    <article className={`txn-card status-${step.status || 'unknown'} ${focusRequest?.node_id === step.node_id ? 'is-focused' : ''}`}>
      <aside className="txn-step-col">
        <div className="txn-step-icon">
          <NodeIcon type={step.node_type} size={26} />
        </div>
        <h3>{label}</h3>
        <div className="txn-step-time">
          <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="12" cy="12" r="9" />
            <polyline points="12 7 12 12 15 14" />
          </svg>
          {relativeTime(step.started_at)}
        </div>
        <span className={`txn-status status-${step.status || 'unknown'}`}>
          {statusLabel(step.status)}
        </span>
        <div className="txn-step-meta">
          <span>{formatDuration(step.duration_ms)}</span>
          {step.iterations > 1 && <span>{step.iterations} iterations</span>}
        </div>
      </aside>

      <div className="txn-content">
        {failed && step.error && (
          <div className="txn-error">
            <strong>Step failed</strong>
            <span>
              {step.error.message || step.error.error || step.error.details || JSON.stringify(step.error)}
            </span>
          </div>
        )}

        {isLoop ? (
          <LoopResult step={step} items={loopItems} total={loopTotal} />
        ) : (
          <>
        {hasRequestSection ? (
          <>
            <div className="txn-section-label-row">
              <span className="txn-section-label">Request</span>
              {requests.length > 1 && (
                <div className="txn-request-picker">
                  <select
                    value={requestIndex}
                    onChange={(e) => setRequestIndex(Number(e.target.value))}
                    aria-label="Select request"
                  >
                    {requests.map((request, index) => (
                      <option key={request.id || index} value={index}>
                        {index + 1}. {request.http_method || 'GET'} {shortUrl(request.endpoint_url)}
                      </option>
                    ))}
                  </select>
                  <span>{requestIndex + 1} of {requestCount}</span>
                </div>
              )}
            </div>

            {activeRequest && (
              <div className="txn-request">
                <div className="txn-request-line">
                  <span className={`txn-method method-${String(activeRequest.http_method || 'GET').toLowerCase()}`}>
                    {activeRequest.http_method || 'GET'}
                  </span>
                  <code title={activeRequest.endpoint_url}>{shortUrl(activeRequest.endpoint_url)}</code>
                  {activeRequest.http_status_code != null && (
                    <span className={`txn-http status-${activeRequest.http_status_code < 400 ? 'success' : 'failed'}`}>
                      {activeRequest.http_status_code}
                    </span>
                  )}
                  <span className="txn-duration">{formatDuration(activeRequest.duration_ms)}</span>
                </div>
                <pre className="txn-pre">{buildRequestText(activeRequest)}</pre>
                {activeRequest.request_payload != null && (
                  <details className="txn-details">
                    <summary>Request body</summary>
                    <JsonTree value={activeRequest.request_payload} search={search} showToolbar={false} />
                  </details>
                )}
              </div>
            )}

            {!hasRequests && configuredRequest && (
              <div className="txn-request">
                <pre className="txn-pre">{configuredRequest}</pre>
                {step.parameters && (
                  <details className="txn-details">
                    <summary>Step configuration</summary>
                    <JsonTree value={step.parameters} search={search} showToolbar={false} />
                  </details>
                )}
              </div>
            )}

            {requestCount > requests.length && (
              <p className="txn-note">
                Showing {requests.length} of {requestCount} requests.{' '}
                <Link to={`/executions/${executionId}/transactions?node=${encodeURIComponent(step.node_id)}`}>
                  View all transactions →
                </Link>
              </p>
            )}
          </>
        ) : null}

        <div className="txn-section-label-row txn-response-heading">
          <span className="txn-section-label">{hasRequestSection ? 'Response' : 'Result'}</span>
          <div className="txn-response-tools">
            {truncation && !fullOutput && (
              <button
                type="button"
                className="txn-load-all"
                onClick={loadFullOutput}
                disabled={loadingFull}
                title="Load the complete stored output for this step"
              >
                {loadingFull ? 'Loading…' : `Show all ${truncation.total.toLocaleString()}`}
              </button>
            )}
            <ViewTabs value={tab} onChange={setTab} />
          </div>
        </div>

        {fullError && <p className="txn-note txn-note--error">{fullError}</p>}

        <div className="txn-response">
          {responseValue == null ? (
            <p className="txn-empty">No payload captured for this step.</p>
          ) : tab === 'raw' ? (
            <pre className="txn-pre txn-raw">{JSON.stringify(responseValue, null, 2)}</pre>
          ) : (
            <JsonTree value={responseValue} search={search} initialChunkLimit={1000} />
          )}
        </div>
          </>
        )}
      </div>
    </article>
  )
}

export default function ExecutionTransaction({ executionId, search, focusRequest = null }) {
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [query, setQuery] = useState('')
  const [visibleLimit, setVisibleLimit] = useState(100)

  useEffect(() => {
    let active = true
    setVisibleLimit(100)
    setLoading(true)
    setError(null)
    api
      .getExecutionTransaction(executionId)
      .then((res) => {
        if (active) setData(res)
      })
      .catch((err) => {
        if (active) setError(err.message || 'Could not load transaction steps.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [executionId])

  useEffect(() => {
    if (!focusRequest || !data) return undefined
    const timer = setTimeout(() => {
      document.querySelector('.txn-card.is-focused')?.scrollIntoView({
        behavior: 'smooth',
        block: 'center',
      })
    }, 250)
    return () => clearTimeout(timer)
  }, [focusRequest, data])

  const filteredSteps = useMemo(() => {
    const steps = data?.steps || []
    const q = query.trim().toLowerCase()
    if (!q) return steps
    return steps.filter((step) => {
      if (`${step.name} ${step.node_id} ${step.node_type}`.toLowerCase().includes(q)) return true
      return (step.requests || []).some((request) =>
        `${request.http_method} ${request.endpoint_url}`.toLowerCase().includes(q),
      )
    })
  }, [data, query])

  useEffect(() => {
    setVisibleLimit(100)
  }, [query])

  const visibleSteps = useMemo(() => {
    if (!focusRequest) return filteredSteps.slice(0, visibleLimit)
    const focusedIndex = filteredSteps.findIndex((step) => step.node_id === focusRequest.node_id)
    return filteredSteps.slice(0, Math.max(visibleLimit, focusedIndex + 1))
  }, [filteredSteps, focusRequest, visibleLimit])

  if (loading) return <LoadingSkeleton rows={5} />

  if (error) {
    return (
      <div className="txn-empty-state">
        <h4>Could not load transaction steps</h4>
        <p>{error}</p>
      </div>
    )
  }

  if (!data?.steps?.length) {
    return (
      <div className="txn-empty-state">
        <h4>No steps recorded</h4>
        <p>This execution has no step trace data yet.</p>
      </div>
    )
  }

  return (
    <div className="txn-view">
      <div className="txn-toolbar">
        <div className="txn-search">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <circle cx="11" cy="11" r="8" />
            <line x1="21" y1="21" x2="16.65" y2="16.65" />
          </svg>
          <input
            type="search"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search steps or requests…"
            aria-label="Search transaction steps"
          />
        </div>
        <span className="txn-count">
          {filteredSteps.length} of {data.steps.length} step{data.steps.length === 1 ? '' : 's'}
        </span>
      </div>

      {filteredSteps.length === 0 ? (
        <div className="txn-empty-state">
          <h4>No matching steps</h4>
          <p>No step or request matches “{query}”.</p>
        </div>
      ) : (
        <div className="txn-list">
          {visibleSteps.map((step) => (
            <TransactionCard
              key={step.node_id}
              step={step}
              executionId={executionId}
              search={search}
              focusRequest={focusRequest?.node_id === step.node_id ? focusRequest : null}
            />
          ))}
          {filteredSteps.length > visibleSteps.length && (
            <button
              type="button"
              className="ghost small"
              onClick={() => setVisibleLimit((value) => value + 100)}
            >
              Show more ({filteredSteps.length - visibleSteps.length})
            </button>
          )}
        </div>
      )}
    </div>
  )
}
