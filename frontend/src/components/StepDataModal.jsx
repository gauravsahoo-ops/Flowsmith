import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { Link } from 'react-router-dom'

import JsonTree from './JsonTree'
import { NodeIcon } from './NodeIcons'
import { useExecutionStore } from '../stores/executionStore'
import { useStepDataStore } from '../stores/stepDataStore'
import { useWorkflowStore } from '../stores/workflowStore'
import './StepDataModal.css'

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
  if (value < 60_000) return `${(value / 1000).toFixed(1)}s`
  return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
}

function statusLabel(status) {
  if (!status) return 'Unknown'
  return String(status).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

function formatHeaderValue(value) {
  if (value == null) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch {
    return String(value)
  }
}

function buildRequestText(request) {
  const lines = [
    `${request.http_method || 'GET'} ${request.endpoint_url || ''} HTTP/1.1`,
  ]
  for (const [key, value] of Object.entries(request.request_headers || {})) {
    lines.push(`${key}: ${formatHeaderValue(value)}`)
  }
  return lines.join('\n')
}

function shortUrl(value) {
  if (!value) return '—'
  try {
    const url = new URL(value)
    const path = `${url.pathname}${url.search}`
    return `${url.host}${path.length > 40 ? `${path.slice(0, 40)}…` : path}`
  } catch {
    return String(value).slice(0, 48)
  }
}

function configuredRequestLine(params) {
  const method = String(params?.method || params?.httpMethod || 'GET').toUpperCase()
  const url = params?.download_url || params?.url || params?.endpoint_url
  return url ? `${method} ${url} HTTP/1.1` : null
}

export default function StepDataModal() {
  const open = useStepDataStore((s) => s.modalOpen)
  const activeNode = useStepDataStore((s) => s.activeNode)
  const runs = useStepDataStore((s) => s.runs)
  const selectedRunId = useStepDataStore((s) => s.selectedRunId)
  const loading = useStepDataStore((s) => s.loading)
  const detailLoading = useStepDataStore((s) => s.detailLoading)
  const detailError = useStepDataStore((s) => s.detailError)
  const error = useStepDataStore((s) => s.error)
  const close = useStepDataStore((s) => s.close)
  const selectRun = useStepDataStore((s) => s.selectRun)
  const total = useStepDataStore((s) => s.total)
  const hasMore = useStepDataStore((s) => s.hasMore)
  const loadingMore = useStepDataStore((s) => s.loadingMore)
  const loadMore = useStepDataStore((s) => s.loadMore)
  const refresh = useStepDataStore((s) => s.refresh)
  const workflowId = useStepDataStore((s) => s.workflowId)
  const executionRunning = useExecutionStore((s) =>
    s.status === 'running' || s.status === 'queued' || s.status === 'cancelling',
  )
  const currentNode = useWorkflowStore((s) => {
    if (!activeNode?.id) return null
    return s.nodes.find((n) => n.id === activeNode.id)?.data?.node || null
  })

  const [tab, setTab] = useState('explorer')
  const [requestIndex, setRequestIndex] = useState(0)

  const run = useMemo(
    () => runs.find((item) => item.id === selectedRunId) || runs[0] || null,
    [runs, selectedRunId],
  )
  const requests = run?.requests || []
  const activeRequest = requests[requestIndex] || requests[0] || null
  const configParams = run?.node?.parameters || currentNode?.parameters || null
  const totalRequests = run?.request_count ?? requests.length
  const runDetailPending = Boolean(run && run.payload_loaded === false)
  const outputValue = activeRequest?.response_payload ?? run?.step?.outputs ?? null
  const inputValue = activeRequest?.request_payload ?? run?.step?.inputs ?? null
  const errorMessage =
    run?.step?.error_message ||
    run?.step?.error?.message ||
    run?.step?.error?.error ||
    activeRequest?.error_message ||
    null

  useEffect(() => {
    setRequestIndex(0)
  }, [selectedRunId])

  useEffect(() => {
    if (!open) return undefined
    function onKeyDown(e) {
      if (e.key === 'Escape') close()
    }
    const previousOverflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    window.addEventListener('keydown', onKeyDown)
    return () => {
      document.body.style.overflow = previousOverflow
      window.removeEventListener('keydown', onKeyDown)
    }
  }, [open, close])

  useEffect(() => {
    if (runs.length) setTab('explorer')
  }, [runs.length])

  const hasLiveRun = runs.some((item) => item.live || item.status === 'running')
  useEffect(() => {
    if (!open || (!hasLiveRun && !executionRunning)) return undefined
    const timer = setInterval(() => {
      refresh()
    }, 1000)
    return () => clearInterval(timer)
  }, [open, hasLiveRun, executionRunning, refresh])

  if (!open || typeof document === 'undefined') return null

  return createPortal(
    <div
      className="step-data-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div
        className="step-data-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`Step Data for ${activeNode?.name || 'node'}`}
      >
        <header className="step-data-header">
          <div className="step-data-heading">
            <span className="step-data-heading-icon">
              <NodeIcon type={activeNode?.type} size={20} />
            </span>
            <div>
              <h2>
                Step Data <span>for {activeNode?.name || activeNode?.id}</span>
              </h2>
              <p>
                {runs.length
                  ? `Showing ${runs.length} of ${total || runs.length} transaction${(total || runs.length) === 1 ? '' : 's'} for this step.`
                  : 'Transaction history for this step.'}
              </p>
            </div>
          </div>
          <button
            type="button"
            className="step-data-close"
            onClick={close}
            aria-label="Close step data"
            title="Close"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </header>

        <div className="step-data-body">
          {loading ? (
            <div className="step-data-status">Loading step data…</div>
          ) : error ? (
            <div className="step-data-status step-data-status--error">{error}</div>
          ) : !runs.length ? (
            <div className="step-data-status">
              No stored data for this step yet. Run the step to capture its first result.
            </div>
          ) : (
            <>
              <aside
                className="step-data-runs"
                aria-label="Transaction history"
                onScroll={(e) => {
                  const el = e.currentTarget
                  if (
                    hasMore &&
                    !loadingMore &&
                    el.scrollTop + el.clientHeight >= el.scrollHeight - 60
                  ) {
                    loadMore()
                  }
                }}
              >
                <div className="step-data-runs-title">
                  Showing {runs.length} of {total || runs.length} transactions
                </div>
                {runs.map((item, index) => {
                  const itemStatus = item.step?.status || item.status
                  const selected = item.id === run?.id
                  return (
                    <button
                      key={item.id}
                      type="button"
                      className={`step-data-run ${selected ? 'is-active' : ''}`}
                      onClick={() => selectRun(item.id)}
                      title={new Date(item.started_at).toLocaleString()}
                    >
                      <span className={`step-data-run-dot status-${itemStatus}`} />
                      <span className="step-data-run-copy">
                        <strong>{relativeTime(item.started_at)}</strong>
                        <small>
                          {statusLabel(itemStatus)} · {formatDuration(item.step?.duration_ms ?? item.duration_ms)}
                        </small>
                      </span>
                      <span className="step-data-run-index">
                        #{Math.max((total || runs.length) - index, 1)}
                      </span>
                    </button>
                  )
                })}
                {hasMore && (
                  <button
                    type="button"
                    className="ghost small step-data-load-more"
                    onClick={loadMore}
                    disabled={loadingMore}
                    style={{ margin: '8px 10px', width: 'calc(100% - 20px)' }}
                  >
                    {loadingMore
                      ? 'Loading…'
                      : `Load more (${runs.length} of ${total})`}
                  </button>
                )}
              </aside>

              <section className="step-data-detail">
                <div className="step-data-run-header">
                  <span className={`step-data-badge status-${run.step?.status || run.status}`}>
                    {statusLabel(run.step?.status || run.status)}
                  </span>
                  <span>{relativeTime(run.started_at)}</span>
                  <span className="step-data-meta-sep">·</span>
                  <span>{formatDuration(run.step?.duration_ms ?? run.duration_ms)}</span>
                  <span className="step-data-meta-sep">·</span>
                  <code title={run.execution_id}>{run.execution_id}</code>
                </div>

                {errorMessage && (
                  <div className="step-data-error-box">
                    <strong>{run.step?.error?.error || 'Step error'}</strong>
                    <span>{errorMessage}</span>
                  </div>
                )}

                {runDetailPending ? (
                  <div className="step-data-status">
                    {detailError ||
                      (detailLoading ? 'Loading step data…' : 'Preparing step data…')}
                  </div>
                ) : (
                  <>
                <h3>Request</h3>
                {requests.length ? (
                  <>
                    {requests.length > 1 && (
                      <div className="step-data-request-picker">
                        <label htmlFor="step-data-request-select">Request</label>
                        <select
                          id="step-data-request-select"
                          className="step-data-response-select"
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
                        <span className="step-data-request-count">
                          {requestIndex + 1} of {totalRequests}
                        </span>
                      </div>
                    )}
                    {activeRequest && (
                      <div className="step-data-request">
                        <div className="step-data-request-line">
                          <span className={`step-data-method method-${String(activeRequest.http_method || 'GET').toLowerCase()}`}>
                            {activeRequest.http_method || 'GET'}
                          </span>
                          <code title={activeRequest.endpoint_url}>{shortUrl(activeRequest.endpoint_url)}</code>
                          {activeRequest.http_status_code != null && (
                            <span className={`step-data-http status-${activeRequest.http_status_code < 400 ? 'success' : 'failed'}`}>
                              {activeRequest.http_status_code}
                            </span>
                          )}
                          <span className="step-data-request-duration">{formatDuration(activeRequest.duration_ms)}</span>
                        </div>
                        <pre className="step-data-pre">{buildRequestText(activeRequest)}</pre>
                        {activeRequest.request_payload != null && (
                          <details className="step-data-details">
                            <summary>Request body</summary>
                            <JsonTree value={activeRequest.request_payload} showToolbar={false} defaultExpandDepth={2} />
                          </details>
                        )}
                      </div>
                    )}
                    {totalRequests > requests.length && (
                      <p className="step-data-note">
                        Showing the first {requests.length} of {totalRequests} requests. Open Executions for the complete request history.
                      </p>
                    )}
                  </>
                ) : (
                  <div className="step-data-fallback">
                    {configuredRequestLine(configParams) && (
                      <pre className="step-data-pre">{configuredRequestLine(configParams)}</pre>
                    )}
                    <p>No outbound request was captured for this step. Showing its configuration and input data.</p>
                    {configParams && (
                      <details className="step-data-details" open>
                        <summary>Step configuration</summary>
                        <JsonTree value={configParams} showToolbar={false} defaultExpandDepth={2} />
                      </details>
                    )}
                    {run.step?.inputs != null && (
                      <details className="step-data-details">
                        <summary>Input data</summary>
                        <JsonTree value={run.step.inputs} showToolbar={false} defaultExpandDepth={2} />
                      </details>
                    )}
                  </div>
                )}

                <div className="step-data-response-heading">
                  <h3>Response</h3>
                </div>

                <div className="step-data-tabs" role="tablist" aria-label="Response view">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={tab === 'explorer'}
                    className={tab === 'explorer' ? 'active' : ''}
                    onClick={() => setTab('explorer')}
                  >
                    Explorer
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={tab === 'raw'}
                    className={tab === 'raw' ? 'active' : ''}
                    onClick={() => setTab('raw')}
                  >
                    Raw
                  </button>
                </div>

                <div className="step-data-response">
                  {outputValue == null ? (
                    <div className="step-data-fallback">
                      <p>No response payload was captured for this run.</p>
                      {inputValue != null && (
                        <JsonTree value={inputValue} showToolbar={false} defaultExpandDepth={2} />
                      )}
                    </div>
                  ) : tab === 'raw' ? (
                    <pre className="step-data-pre step-data-raw">
                      {JSON.stringify(outputValue, null, 2)}
                    </pre>
                  ) : (
                    <JsonTree value={outputValue} initialChunkLimit={1000} />
                  )}
                </div>
                  </>
                )}
              </section>
            </>
          )}
        </div>

        <footer className="step-data-footer">
          <span>
            {runs.length
              ? `Showing ${runs.length} of ${total || runs.length} transaction${(total || runs.length) === 1 ? '' : 's'}.${hasMore ? ' Scroll or use Load more to see all.' : ' For older history, open Executions.'}`
              : 'Transaction history is available in Executions.'}
          </span>
          {workflowId && (
            <Link
              to={`/executions?workflow_id=${encodeURIComponent(workflowId)}`}
              onClick={close}
              className="step-data-logs-link"
            >
              View all in Executions →
            </Link>
          )}
        </footer>
      </div>
    </div>,
    document.body,
  )
}
