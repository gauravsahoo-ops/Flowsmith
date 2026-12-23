import { useEffect, useState, useCallback, useRef } from 'react'
import { useParams, useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import PageHeader from '../components/shared/PageHeader'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import ExecutionTimeline from '../components/ExecutionTimeline'
import ExecutionTransaction from '../components/ExecutionTransaction'
import StepDetail from '../components/StepDetail'
import JsonTree from '../components/JsonTree'
import VirtualList from '../components/shared/VirtualList'
import { NodeIcon } from '../components/NodeIcons'

const STATUS_LABEL = {
  success: 'Success',
  failed: 'Failed',
  cancelled: 'Cancelled',
  running: 'Running…',
  queued: 'Queued…',
  waiting_approval: 'Waiting Approval',
  partial_success: 'Partial Success',
  retrying: 'Retrying…',
}

function fmtTime(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleString()
}

function fmtDur(s, f) {
  if (!s) return '—'
  const ms = f ? new Date(f) - new Date(s) : Date.now() - new Date(s)
  if (ms < 1000) return `${Math.max(0, Math.round(ms))}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

function initialMetaNode(rows) {
  const initial =
    rows.find((step) => step.status === 'failed' || step.status === 'error') ||
    rows.find((step) => !['schedule', 'cron', 'manual_trigger'].includes(step.node_type)) ||
    rows[0]
  return initial?.node_id || null
}

export default function ExecutionDetailPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()

  const initialTab = searchParams.get('tab') || 'transaction'
  const targetNodeId = searchParams.get('node')
  const targetRequestId = searchParams.get('request_id')
  const searchHighlight = searchParams.get('search')
  const highlightField = searchParams.get('highlight')

  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [tab, setTab] = useState(initialTab)
  const [selected, setSelected] = useState(targetNodeId || null)
  const [copiedId, setCopiedId] = useState(false)
  const [traceMetaRows, setTraceMetaRows] = useState([])
  const [traceMetaTotal, setTraceMetaTotal] = useState(0)
  const [traceMetaLoading, setTraceMetaLoading] = useState(false)
  const [traceMetaError, setTraceMetaError] = useState(null)
  const [selectedStepPayload, setSelectedStepPayload] = useState(null)
  const [rawTraceRows, setRawTraceRows] = useState([])
  const [rawTraceLoading, setRawTraceLoading] = useState(false)
  const [rawTraceError, setRawTraceError] = useState(null)
  const [rawTracePagination, setRawTracePagination] = useState(null)
  const [rawTraceAll, setRawTraceAll] = useState(false)
  const traceMetaLoadedKeyRef = useRef(null)
  const traceMetaRequestRef = useRef(0)
  const rawTraceRequestRef = useRef(0)

  // AI explanation state
  const [explain, setExplain] = useState(null)
  const [explaining, setExplaining] = useState(false)

  // Outbound API Telemetry inspector state
  const [apiRequests, setApiRequests] = useState([])
  const [requestsPage, setRequestsPage] = useState(1)
  const [requestsMeta, setRequestsMeta] = useState({ page: 1, pageSize: 50, total: 0 })
  const [selectedRequestId, setSelectedRequestId] = useState(null)
  const [selectedRequestDetail, setSelectedRequestDetail] = useState(null)
  const [loadingRequests, setLoadingRequests] = useState(false)
  const [copiedPayload, setCopiedPayload] = useState(null)
  const requestsAbortRef = useRef(null)
  const targetRequestFocusRef = useRef(Boolean(targetRequestId))

  // Retry history state
  const [retryHistory, setRetryHistory] = useState([])
  const [loadingRetries, setLoadingRetries] = useState(false)

  // Retry confirmation dialog state
  const [retryModalOpen, setRetryModalOpen] = useState(false)
  const [retrying, setRetrying] = useState(false)
  const [retryReason, setRetryReason] = useState('')

  useEffect(() => {
    setRequestsPage(1)
    targetRequestFocusRef.current = Boolean(targetRequestId)
  }, [id, targetRequestId])

  // Load execution core payload. The transaction view only needs the compact
  // summary; trace tabs stream lightweight metadata and fetch step payloads on
  // demand instead of downloading multi-MB per-record traces upfront.
  const fetchExecution = useCallback((silent = false) => {
    if (!silent) setLoading(true)
    return api.getExecutionSummary(id)
      .then((d) => {
        setData(d)
        setError(null)
      })
      .catch((e) => {
        if (!silent) setError(e.message)
      })
      .finally(() => {
        if (!silent) setLoading(false)
      })
  }, [id])

  useEffect(() => {
    fetchExecution()
  }, [fetchExecution])

  const loadFullNodeOutput = useCallback(
    (nodeId) =>
      api
        .getExecutionNodeOutput(id, nodeId)
        .then((res) => res?.output ?? res),
    [id],
  )

  // Sync state if URL search parameters change
  useEffect(() => {
    if (initialTab) setTab(initialTab)
    if (targetNodeId) setSelected(targetNodeId)
    if (targetRequestId) setSelectedRequestId(targetRequestId)
  }, [initialTab, targetNodeId, targetRequestId])

  const usesMetaTrace = tab === 'timeline' || tab === 'steps'
  const traceLoadKey = data?.id === id ? `${id}:${data?.status || 'loading'}` : null

  // Clear per-execution trace views when navigating to another run.
  useEffect(() => {
    traceMetaRequestRef.current += 1
    rawTraceRequestRef.current += 1
    traceMetaLoadedKeyRef.current = null
    setTraceMetaRows([])
    setTraceMetaTotal(0)
    setTraceMetaLoading(false)
    setTraceMetaError(null)
    setSelectedStepPayload(null)
    setRawTraceRows([])
    setRawTraceLoading(false)
    setRawTraceError(null)
    setRawTracePagination(null)
    setRawTraceAll(false)
  }, [id])

  // Steps/Timeline only need compact step metadata. Per-step inputs/outputs
  // are fetched for the selected row below.
  useEffect(() => {
    if (!usesMetaTrace || !traceLoadKey) return
    if (traceMetaLoadedKeyRef.current === traceLoadKey) return
    const requestId = traceMetaRequestRef.current + 1
    traceMetaRequestRef.current = requestId
    setTraceMetaLoading(true)
    setTraceMetaError(null)
    api.getExecutionTrace(id, { includePayloads: false })
      .then((res) => {
        if (traceMetaRequestRef.current !== requestId) return
        const rows = Array.isArray(res?.steps)
          ? res.steps.map((step, index) => ({ ...step, __traceIndex: index }))
          : []
        setTraceMetaRows(rows)
        setTraceMetaTotal(res?.pagination?.total ?? rows.length)
        traceMetaLoadedKeyRef.current = traceLoadKey
        setTraceMetaLoading(false)
      })
      .catch((err) => {
        if (traceMetaRequestRef.current !== requestId) return
        setTraceMetaError(err?.message || 'Could not load execution steps.')
        setTraceMetaLoading(false)
      })
  }, [id, usesMetaTrace, traceLoadKey])

  useEffect(() => {
    if (!usesMetaTrace || traceMetaRows.length === 0) return
    setSelected((prev) => {
      if (prev && traceMetaRows.some((step) => step.node_id === prev)) return prev
      if (targetNodeId && traceMetaRows.some((step) => step.node_id === targetNodeId)) {
        return targetNodeId
      }
      return initialMetaNode(traceMetaRows) || prev
    })
  }, [usesMetaTrace, traceMetaRows, targetNodeId])

  const effectiveMetaNode = selected || initialMetaNode(traceMetaRows)
  const activeMetaStep = traceMetaRows.find((step) => step.node_id === effectiveMetaNode) || traceMetaRows[0] || null
  const selectedTraceIndex = activeMetaStep?.__traceIndex ?? null
  const selectedPayloadKey = selectedTraceIndex != null ? `${id}:${selectedTraceIndex}` : null

  // Fetch the selected step's payload page (a single row) on demand.
  useEffect(() => {
    if (!usesMetaTrace || selectedTraceIndex == null || !selectedPayloadKey) return undefined
    let active = true
    setSelectedStepPayload((prev) => (
      prev?.key === selectedPayloadKey ? prev : { key: selectedPayloadKey, data: null, loading: true }
    ))
    api.getExecutionTrace(id, { offset: selectedTraceIndex, limit: 1 })
      .then((res) => {
        if (!active) return
        setSelectedStepPayload({
          key: selectedPayloadKey,
          data: Array.isArray(res?.steps) ? res.steps[0] || null : null,
          loading: false,
        })
      })
      .catch((err) => {
        if (!active) return
        setSelectedStepPayload({
          key: selectedPayloadKey,
          data: null,
          loading: false,
          error: err?.message || 'Could not load step details.',
        })
      })
    return () => { active = false }
  }, [id, usesMetaTrace, selectedTraceIndex, selectedPayloadKey])

  // Raw Trace JSON is an explicit full-preview view; load it only on demand.
  useEffect(() => {
    if (tab !== 'trace' || !traceLoadKey) return undefined
    const requestId = rawTraceRequestRef.current + 1
    rawTraceRequestRef.current = requestId
    let active = true
    setRawTraceLoading(true)
    setRawTraceError(null)
    api.getExecutionTrace(id, rawTraceAll ? { all: true } : {})
      .then((res) => {
        if (!active || rawTraceRequestRef.current !== requestId) return
        setRawTraceRows(Array.isArray(res?.steps) ? res.steps : [])
        setRawTracePagination(res?.pagination || null)
        setRawTraceLoading(false)
      })
      .catch((err) => {
        if (!active || rawTraceRequestRef.current !== requestId) return
        setRawTraceError(err?.message || 'Could not load execution trace.')
        setRawTraceLoading(false)
      })
    return () => { active = false }
  }, [id, tab, traceLoadKey, rawTraceAll])

  // Live auto-poll while running, queued, or retrying
  const isRunning = Boolean(
    data && ['running', 'queued', 'waiting_approval', 'retrying'].includes(data.status),
  )

  useEffect(() => {
    if (!isRunning) return
    const timer = setInterval(() => {
      if (typeof document !== 'undefined' && document.hidden) return
      fetchExecution(true)
    }, 2000)
    return () => clearInterval(timer)
  }, [isRunning, fetchExecution])

  // Load a page of API requests when viewing the API Inspector.
  useEffect(() => {
    if (tab !== 'requests') return

    requestsAbortRef.current?.abort()
    const ctrl = new AbortController()
    requestsAbortRef.current = ctrl
    setLoadingRequests(true)
    const focusRequestId = targetRequestFocusRef.current ? targetRequestId : undefined
    api
      .getExecutionRequests(
        id,
        { page: requestsPage, pageSize: 50, requestId: focusRequestId },
        { signal: ctrl.signal },
      )
      .then((res) => {
        if (ctrl.signal.aborted) return
        const reqs = Array.isArray(res?.data) ? res.data : []
        const meta = res?.meta || { page: requestsPage, pageSize: 50, total: reqs.length }
        setApiRequests(reqs)
        setRequestsMeta(meta)
        targetRequestFocusRef.current = false
        if (meta.page && meta.page !== requestsPage) {
          setRequestsPage(meta.page)
        }
        if (reqs.length > 0) {
          if (targetRequestId && reqs.some((r) => r.id === targetRequestId)) {
            setSelectedRequestId(targetRequestId)
          } else {
            setSelectedRequestId(reqs[0].id)
          }
        } else {
          setSelectedRequestId(null)
          setSelectedRequestDetail(null)
        }
      })
      .catch(() => {
        if (!ctrl.signal.aborted) {
          setApiRequests([])
          setRequestsMeta({ page: requestsPage, pageSize: 50, total: 0 })
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoadingRequests(false)
      })

    return () => {
      ctrl.abort()
    }
  }, [id, tab, targetRequestId, requestsPage])

  // Load detailed request payload when selected
  useEffect(() => {
    if (!selectedRequestId) {
      setSelectedRequestDetail(null)
      return
    }
    api
      .getExecutionRequestDetail(id, selectedRequestId)
      .then((detail) => setSelectedRequestDetail(detail))
      .catch(() => setSelectedRequestDetail(null))
  }, [id, selectedRequestId])

  // Load Retry History when switching to 'retries' tab
  useEffect(() => {
    if (tab === 'retries') {
      setLoadingRetries(true)
      api
        .getExecutionRetries(id)
        .then((res) => {
          const rets = res?.data || res || []
          setRetryHistory(Array.isArray(rets) ? rets : [])
        })
        .catch(() => setRetryHistory([]))
        .finally(() => setLoadingRetries(false))
    }
  }, [id, tab])

  async function handleConfirmRetry() {
    if (retrying) return
    setRetrying(true)
    setError(null)
    try {
      const idempotencyKey = `retry_${id}_${Date.now()}`
      const res = await api.retryExecution(id, {
        idempotency_key: idempotencyKey,
        retry_reason: retryReason || 'Manual retry from execution inspector',
      })
      setRetryModalOpen(false)
      const nextId = res?.execution_id || res?.id
      if (nextId) {
        navigate(`/executions/${nextId}`)
      } else {
        fetchExecution()
      }
    } catch (e) {
      setError(`Retry failed: ${e.message}`)
    } finally {
      setRetrying(false)
    }
  }

  async function handleCancel() {
    try {
      await api.cancel(id)
      setData((d) => (d ? { ...d, status: 'cancelled' } : d))
    } catch (e) {
      setError(e.message)
    }
  }

  async function handleExplain() {
    if (explaining) return
    setExplaining(true)
    try {
      const r = await api.explain(id)
      setExplain({ ok: true, text: r.explanation })
    } catch (e) {
      setExplain({ ok: false, text: e.message })
    } finally {
      setExplaining(false)
    }
  }

  function copyText(val, key) {
    if (navigator?.clipboard?.writeText) {
      navigator.clipboard.writeText(typeof val === 'string' ? val : JSON.stringify(val, null, 2))
      if (key === 'id') {
        setCopiedId(true)
        setTimeout(() => setCopiedId(false), 2000)
      } else {
        setCopiedPayload(key)
        setTimeout(() => setCopiedPayload(null), 2000)
      }
    }
  }

  if (loading) {
    return (
      <div className="page">
        <PageHeader title="Execution" />
        <LoadingSkeleton rows={8} />
      </div>
    )
  }

  if (error && !data) {
    return (
      <div className="page">
        <PageHeader title="Execution" />
        <div className="banner-inline err">{error}</div>
        <button className="ghost" onClick={() => navigate('/executions')} style={{ marginTop: 12 }}>
          Back to Executions
        </button>
      </div>
    )
  }

  if (!data) return null

  const fallbackSteps = (data.trace || []).map((s, index) => ({ ...s, __traceIndex: index }))
  const steps = traceMetaRows.length ? traceMetaRows : fallbackSteps
  const selectedMetaStep = steps.find((s) => s.node_id === selected) || steps[0] || null
  const selectedStep = selectedMetaStep
    ? {
        ...selectedMetaStep,
        ...(
          selectedStepPayload?.key === `${id}:${selectedMetaStep.__traceIndex}` && selectedStepPayload.data
            ? selectedStepPayload.data
            : {}
        ),
      }
    : null
  const terminal = ['success', 'failed', 'cancelled', 'partial_success'].includes(data.status)
  const isFailed = data.status === 'failed' || Boolean(data.error)

  const httpSuccess = data.http_status_code && data.http_status_code >= 200 && data.http_status_code < 300
  const httpError = data.http_status_code && data.http_status_code >= 400

  return (
    <div className="page execution-detail-page">
      <PageHeader
        title={`Execution ${id}`}
        description={`${data.workflow_name || data.workflow_id} · ${STATUS_LABEL[data.status] || data.status}`}
        breadcrumbs={[{ label: 'Executions', href: '/executions' }, { label: id }]}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button className="ghost" onClick={() => navigate('/executions')}>
              ← Back
            </button>
            {isFailed && (
              <button className="ghost" onClick={handleExplain} disabled={explaining}>
                {explaining ? 'Analyzing…' : '✨ AI Diagnostics'}
              </button>
            )}
            {(data.status === 'running' || data.status === 'waiting_approval' || data.status === 'queued') && (
              <button className="danger" onClick={handleCancel}>
                Cancel Run
              </button>
            )}
            {terminal && (
              <button
                className="primary"
                onClick={() => setRetryModalOpen(true)}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                <span>↻ Re-execute</span>
              </button>
            )}
          </div>
        }
      />

      {/* Search highlight context banner */}
      {searchHighlight && (
        <div
          style={{
            background: 'linear-gradient(90deg, rgba(16, 185, 129, 0.16) 0%, rgba(5, 150, 105, 0.08) 100%)',
            border: '1px solid rgba(16, 185, 129, 0.35)',
            borderRadius: 8,
            padding: '8px 14px',
            margin: '12px 0 4px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            fontSize: 12.5,
            color: '#d1fae5',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <span style={{ fontWeight: 700, color: '#34d399' }}>Matched Query:</span>
            <code style={{ background: 'rgba(0,0,0,0.3)', padding: '2px 8px', borderRadius: 4, color: '#f8fafc' }}>
              {searchHighlight}
            </code>
            {highlightField && (
              <span style={{ color: '#94a3b8' }}>
                Field: <strong style={{ color: '#a7f3d0' }}>{highlightField}</strong>
              </span>
            )}
          </div>
          <button
            type="button"
            className="ghost"
            style={{ fontSize: 11, padding: '2px 8px', color: '#94a3b8' }}
            onClick={() => {
              const p = new URLSearchParams(searchParams)
              p.delete('search')
              p.delete('highlight')
              navigate(`/executions/${id}?${p.toString()}`, { replace: true })
            }}
          >
            Clear Highlight
          </button>
        </div>
      )}

      {/* Top Telemetry & Record Processing KPI Cards */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))',
          gap: 14,
          margin: '16px 0',
        }}
      >
        {/* Card 1: Status & Execution Identity */}
        <div
          style={{
            background: 'rgba(19, 23, 34, 0.75)',
            backdropFilter: 'blur(16px)',
            border: '1px solid rgba(255, 255, 255, 0.08)',
            borderRadius: 12,
            padding: '16px 18px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
            <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
              Execution Status
            </span>
            <span className={`status-label status-${data.status}`}>
              {STATUS_LABEL[data.status] || data.status}
            </span>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8 }}>
            <code style={{ fontSize: 12, color: '#f8fafc', background: 'rgba(255,255,255,0.06)', padding: '2px 6px', borderRadius: 4 }}>
              {data.id}
            </code>
            <button
              type="button"
              className="ghost"
              onClick={() => copyText(data.id, 'id')}
              style={{ padding: '2px 6px', fontSize: 11, color: copiedId ? '#34d399' : '#94a3b8' }}
              title="Copy Execution ID"
            >
              {copiedId ? '✓ Copied' : 'Copy'}
            </button>
          </div>

          <div style={{ fontSize: 12, color: 'var(--text-muted)', display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div
              style={
                highlightField === 'started_at'
                  ? {
                      background: 'rgba(16, 185, 129, 0.22)',
                      padding: '3px 8px',
                      borderRadius: 6,
                      border: '1px solid rgba(16, 185, 129, 0.5)',
                      boxShadow: '0 0 10px rgba(16, 185, 129, 0.3)',
                    }
                  : {}
              }
            >
              Started: <strong style={{ color: highlightField === 'started_at' ? '#a7f3d0' : '#e2e8f0' }}>{fmtTime(data.started_at)}</strong>
            </div>
            <div>Duration: <strong style={{ color: '#e2e8f0' }}>{fmtDur(data.started_at, data.finished_at)}</strong></div>
            <div>Trigger: <strong style={{ color: '#e2e8f0' }}>{data.trigger || 'manual'}</strong></div>
          </div>
        </div>

        {/* Card 2: Record Processing Statistics */}
        <div
          style={{
            background: 'rgba(19, 23, 34, 0.75)',
            backdropFilter: 'blur(16px)',
            border: '1px solid rgba(255, 255, 255, 0.08)',
            borderRadius: 12,
            padding: '16px 18px',
          }}
        >
          <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: 12 }}>
            Record Processing Telemetry
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 10, textAlign: 'center' }}>
            <div style={{ background: 'rgba(255,255,255,0.03)', padding: '8px 4px', borderRadius: 6, border: '1px solid rgba(255,255,255,0.05)' }}>
              <div style={{ fontSize: 18, fontWeight: 700, color: '#38bdf8' }}>{(data.records_read || 0).toLocaleString()}</div>
              <div style={{ fontSize: 10.5, color: '#94a3b8', textTransform: 'uppercase' }}>Read</div>
            </div>
            <div style={{ background: 'rgba(255,255,255,0.03)', padding: '8px 4px', borderRadius: 6, border: '1px solid rgba(255,255,255,0.05)' }}>
              <div style={{ fontSize: 18, fontWeight: 700, color: '#34d399' }}>{(data.records_processed || 0).toLocaleString()}</div>
              <div style={{ fontSize: 10.5, color: '#94a3b8', textTransform: 'uppercase' }}>Processed</div>
            </div>
            <div style={{ background: 'rgba(255,255,255,0.03)', padding: '8px 4px', borderRadius: 6, border: '1px solid rgba(255,255,255,0.05)' }}>
              <div style={{ fontSize: 18, fontWeight: 700, color: data.records_failed ? '#f87171' : '#94a3b8' }}>
                {(data.records_failed || 0).toLocaleString()}
              </div>
              <div style={{ fontSize: 10.5, color: '#94a3b8', textTransform: 'uppercase' }}>Failed</div>
            </div>
          </div>

          <div style={{ display: 'flex', justifyContent: 'space-around', marginTop: 10, fontSize: 11, color: 'var(--text-muted)' }}>
            <span>Created: <strong style={{ color: '#e2e8f0' }}>{data.records_created || 0}</strong></span>
            <span>Updated: <strong style={{ color: '#e2e8f0' }}>{data.records_updated || 0}</strong></span>
            <span>Skipped: <strong style={{ color: '#e2e8f0' }}>{data.records_skipped || 0}</strong></span>
          </div>
        </div>

        {/* Card 3: Integration Telemetry (Cyclr metadata) */}
        <div
          style={{
            background: 'rgba(19, 23, 34, 0.75)',
            backdropFilter: 'blur(16px)',
            border: '1px solid rgba(255, 255, 255, 0.08)',
            borderRadius: 12,
            padding: '16px 18px',
          }}
        >
          <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase', marginBottom: 10 }}>
            Integration Telemetry
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <span className="muted">Source:</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, color: '#e2e8f0' }}>
                {data.source_connector && <NodeIcon type={data.source_connector} size={16} />}
                <strong>{data.source_connector || 'Webhook / Trigger'}</strong>
                {data.source_object && <span className="muted">({data.source_object})</span>}
              </span>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
              <span className="muted">Destination:</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, color: '#e2e8f0' }}>
                {data.destination_connector && <NodeIcon type={data.destination_connector} size={16} />}
                <strong>{data.destination_connector || 'Flow Output'}</strong>
                {data.destination_object && <span className="muted">({data.destination_object})</span>}
              </span>
            </div>

            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginTop: 4 }}>
              <span className="muted">HTTP Telemetry:</span>
              {data.http_status_code ? (
                <span
                  style={{
                    padding: '2px 6px',
                    borderRadius: 4,
                    fontFamily: 'monospace',
                    fontWeight: 700,
                    fontSize: 11,
                    background: httpSuccess ? 'rgba(16, 185, 129, 0.15)' : httpError ? 'rgba(239, 68, 68, 0.15)' : 'rgba(255,255,255,0.06)',
                    color: httpSuccess ? '#34d399' : httpError ? '#f87171' : '#cbd5e1',
                    border: `1px solid ${httpSuccess ? 'rgba(16, 185, 129, 0.3)' : httpError ? 'rgba(239, 68, 68, 0.3)' : 'rgba(255,255,255,0.1)'}`,
                  }}
                >
                  {data.http_method || 'HTTP'} {data.http_status_code}
                </span>
              ) : (
                <span className="muted">—</span>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* Universal Search Context Banner */}
      {searchHighlight && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '10px 16px',
            marginBottom: 16,
            background: 'rgba(16, 185, 129, 0.08)',
            border: '1px solid rgba(16, 185, 129, 0.3)',
            borderRadius: 8,
            backdropFilter: 'blur(12px)',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 13 }}>
            <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#34d399" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}>
              <circle cx="11" cy="11" r="8" />
              <line x1="21" y1="21" x2="16.65" y2="16.65" />
            </svg>
            <span style={{ color: '#d1fae5' }}>
              Search Context: <strong>&ldquo;{searchHighlight}&rdquo;</strong>
              {highlightField && <span style={{ opacity: 0.85, marginLeft: 8 }}>(Field: <code>{highlightField}</code>)</span>}
              {targetNodeId && <span style={{ opacity: 0.85, marginLeft: 8 }}>(Node: <code>{targetNodeId}</code>)</span>}
              {targetRequestId && <span style={{ opacity: 0.85, marginLeft: 8 }}>(API: <code>{targetRequestId.slice(0, 10)}…</code>)</span>}
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button
              type="button"
              className="ghost"
              onClick={() => {
                const next = new URLSearchParams(searchParams)
                next.delete('search')
                next.delete('highlight')
                navigate(`/executions/${id}${next.toString() ? `?${next.toString()}` : ''}`, { replace: true })
              }}
              style={{ fontSize: 11.5, padding: '4px 8px', background: 'rgba(255,255,255,0.04)', display: 'inline-flex', alignItems: 'center', gap: 5 }}
            >
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
              <span>Clear</span>
            </button>
            <button
              type="button"
              className="ghost"
              onClick={() => navigate(`/executions?search=${encodeURIComponent(searchHighlight)}`)}
              style={{ fontSize: 11.5, padding: '4px 10px', background: 'rgba(255,255,255,0.04)', color: '#34d399' }}
            >
              All Occurrences
            </button>
          </div>
        </div>
      )}

      {/* Primary Failure Diagnostics Alert */}
      {isFailed && (
        <div
          style={{
            background: 'rgba(239, 68, 68, 0.08)',
            border: '1px solid rgba(239, 68, 68, 0.25)',
            borderRadius: 10,
            padding: '14px 18px',
            marginBottom: 18,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
            <span style={{ color: '#f87171', fontWeight: 700, fontSize: 13, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                <circle cx="12" cy="12" r="10" />
                <line x1="12" y1="8" x2="12" y2="12" />
                <line x1="12" y1="16" x2="12.01" y2="16" />
              </svg>
              Execution Error Diagnostic
            </span>
            {data.error_type && (
              <span
                style={{
                  fontSize: 10.5,
                  fontWeight: 700,
                  padding: '1px 6px',
                  borderRadius: 4,
                  background: 'rgba(239, 68, 68, 0.2)',
                  color: '#fca5a5',
                  border: '1px solid rgba(239, 68, 68, 0.35)',
                }}
              >
                {data.error_type}
              </span>
            )}
            {data.error_code && (
              <code style={{ fontSize: 11, color: '#fca5a5' }}>
                [{data.error_code}]
              </code>
            )}
          </div>

          <div style={{ fontSize: 12.5, color: '#fecaca', lineHeight: 1.5 }}>
            {data.error_summary ||
              (typeof data.error === 'object' ? data.error.message || JSON.stringify(data.error) : String(data.error))}
          </div>
        </div>
      )}

      {explain && (
        <div className={`banner-inline ${explain.ok ? 'info' : 'err'}`} style={{ marginBottom: 16 }}>
          {explain.ok && <strong>AI Diagnostic Insight: </strong>}
          {explain.text}
        </div>
      )}

      {/* Tabs Bar */}
      <div className="debug-tabs" style={{ marginBottom: 14 }}>
        {[
          { id: 'transaction', label: 'Transaction' },
          { id: 'timeline', label: 'Timeline & Spans' },
          { id: 'steps', label: `Steps (${traceMetaTotal || steps.length})` },
          { id: 'requests', label: 'API Inspector' },
          { id: 'retries', label: `Retry History ${data.retry_count ? `(${data.retry_count})` : ''}` },
          { id: 'trace', label: 'Raw Trace (JSON)' },
        ].map((t) => (
          <button
            key={t.id}
            type="button"
            className={`debug-tab ${tab === t.id ? 'active' : ''}`}
            onClick={() => setTab(t.id)}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Tab Body Contents */}
      <div className="debug-body">
        {/* Tab: Cyclr-style execution transaction */}
        {tab === 'transaction' && (
          <ExecutionTransaction executionId={id} search={searchHighlight} />
        )}

        {/* Tab 1: Timeline */}
        {tab === 'timeline' && (
          <div>
            {traceMetaLoading && steps.length === 0 ? (
              <p className="hint">Loading execution steps.</p>
            ) : traceMetaError && steps.length === 0 ? (
              <div className="banner-inline err">{traceMetaError}</div>
            ) : (
              <ExecutionTimeline
                steps={steps}
                selectedId={selected}
                onSelect={(s) => setSelected(s.node_id)}
              />
            )}
            {traceMetaTotal > steps.length && steps.length > 0 && (
              <p className="hint" style={{ fontSize: 11.5, marginTop: 6 }}>
                Showing the first {steps.length.toLocaleString()} of {traceMetaTotal.toLocaleString()} steps.
              </p>
            )}
            {selectedStep && (
              <div style={{ marginTop: 18 }}>
                <StepDetail
                  execution={data}
                  step={selectedStep}
                  search={searchHighlight}
                  highlightField={highlightField}
                  onLoadFullOutput={loadFullNodeOutput}
                  onRetryNode={(nodeId) => {
                    api
                      .retry(id, nodeId)
                      .then(({ execution_id }) => navigate(`/executions/${execution_id}`))
                      .catch((e) => setError(e.message))
                  }}
                />
              </div>
            )}
          </div>
        )}

        {/* Tab 2: Steps Table */}
        {tab === 'steps' && (
          <div className="execution-steps-grid" style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 340px) 1fr', gap: 16 }}>
            <div style={{ minWidth: 0 }}>
              {traceMetaLoading && steps.length === 0 && <p className="hint">Loading execution steps.</p>}
              {traceMetaError && steps.length === 0 && <div className="banner-inline err">{traceMetaError}</div>}
              {!traceMetaLoading && !traceMetaError && steps.length === 0 && (
                <p className="hint">No steps recorded in this run.</p>
              )}
              {steps.length > 0 && (
                <VirtualList
                  items={steps}
                  rowHeight={64}
                  height="min(70vh, 640px)"
                  ariaLabel="Execution steps"
                  getKey={(s, index) => `${s.node_id}-${s.item_index ?? s.__traceIndex ?? index}`}
                  renderRow={(s) => (
                <button
                  className={`step-row ${selected === s.node_id ? 'selected' : ''}`}
                  onClick={() => setSelected(s.node_id)}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    height: 'calc(100% - 6px)',
                    width: '100%',
                    padding: '8px 12px',
                    borderRadius: 7,
                    border: '1px solid var(--border)',
                    background: selected === s.node_id ? 'rgba(16, 185, 129, 0.15)' : 'var(--panel-2)',
                    textAlign: 'left',
                    cursor: 'pointer',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <span
                      className="step-icon"
                      style={{ display: 'grid', placeItems: 'center', lineHeight: 0 }}
                    >
                      {s.status === 'success' ? (
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#34d399" strokeWidth="2.5" aria-hidden="true">
                          <polyline points="20 6 9 17 4 12" />
                        </svg>
                      ) : s.status === 'error' || s.status === 'failed' ? (
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="#f87171" strokeWidth="2.5" aria-hidden="true">
                          <line x1="18" y1="6" x2="6" y2="18" />
                          <line x1="6" y1="6" x2="18" y2="18" />
                        </svg>
                      ) : (
                        <span style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: 'currentColor' }} />
                      )}
                    </span>
                    <div>
                      <div style={{ fontWeight: 600, fontSize: 12.5, color: '#f8fafc' }}>{s.node_id}</div>
                      <div className="muted" style={{ fontSize: 11 }}>{s.node_type}</div>
                    </div>
                  </div>
                  <div style={{ textAlign: 'right' }}>
                    <span className="step-duration" style={{ fontSize: 11, fontFamily: 'monospace' }}>
                      {s.duration_ms != null ? `${s.duration_ms}ms` : ''}
                    </span>
                  </div>
                </button>
                  )}
                />
              )}
              {traceMetaTotal > steps.length && steps.length > 0 && (
                <p className="hint" style={{ fontSize: 11.5, marginTop: 8 }}>
                  Showing the first {steps.length.toLocaleString()} of {traceMetaTotal.toLocaleString()} steps.
                </p>
              )}
            </div>

            {selectedStep ? (
              <StepDetail
                execution={data}
                step={selectedStep}
                search={searchHighlight}
                highlightField={highlightField}
                onLoadFullOutput={loadFullNodeOutput}
                onRetryNode={(nodeId) => {
                  api
                    .retry(id, nodeId)
                    .then(({ execution_id }) => navigate(`/executions/${execution_id}`))
                    .catch((e) => setError(e.message))
                }}
              />
            ) : (
              <div style={{ padding: 24, textAlign: 'center', color: 'var(--text-muted)' }}>
                Select a step on the left to inspect inputs, outputs, and parameters.
              </div>
            )}
          </div>
        )}

        {/* Tab 3: API Request / Response Inspector */}
        {tab === 'requests' && (
          <div>
            {loadingRequests ? (
              <LoadingSkeleton rows={5} />
            ) : apiRequests.length === 0 ? (
              <div style={{ padding: '32px 16px', textAlign: 'center', background: 'var(--panel-2)', borderRadius: 10, border: '1px solid var(--border)' }}>
                <h4 style={{ margin: '0 0 6px', fontSize: 14 }}>No Outbound API Calls</h4>
                <p className="hint" style={{ margin: 0, fontSize: 12.5 }}>
                  This execution did not trigger external HTTP requests or connector network calls.
                </p>
              </div>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'minmax(280px, 360px) 1fr', gap: 16 }}>
                {/* Outbound Request List */}
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {apiRequests.map((req) => {
                    const isOk = req.http_status_code && req.http_status_code >= 200 && req.http_status_code < 300
                    const isErr = req.http_status_code && req.http_status_code >= 400
                    const isSel = selectedRequestId === req.id
                    return (
                      <button
                        key={req.id}
                        type="button"
                        onClick={() => setSelectedRequestId(req.id)}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          padding: '10px 12px',
                          borderRadius: 8,
                          background: isSel ? 'rgba(16, 185, 129, 0.15)' : 'rgba(255, 255, 255, 0.02)',
                          border: `1px solid ${isSel ? 'rgba(16, 185, 129, 0.4)' : 'rgba(255, 255, 255, 0.06)'}`,
                          cursor: 'pointer',
                          textAlign: 'left',
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                          <span
                            style={{
                              fontSize: 10.5,
                              fontFamily: 'monospace',
                              fontWeight: 700,
                              padding: '2px 5px',
                              borderRadius: 4,
                              background: isOk ? 'rgba(16, 185, 129, 0.15)' : isErr ? 'rgba(239, 68, 68, 0.15)' : 'rgba(255,255,255,0.06)',
                              color: isOk ? '#34d399' : isErr ? '#f87171' : '#cbd5e1',
                            }}
                          >
                            {req.http_method} {req.http_status_code || ''}
                          </span>
                          <span
                            style={{
                              fontSize: 12,
                              color: '#f8fafc',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                              whiteSpace: 'nowrap',
                            }}
                            title={req.endpoint_url}
                          >
                            {req.endpoint_url}
                          </span>
                        </div>
                        <span style={{ fontSize: 11, color: '#94a3b8', flexShrink: 0, fontFamily: 'monospace' }}>
                          {req.duration_ms ? `${Math.round(req.duration_ms)}ms` : ''}
                        </span>
                      </button>
                    )
                  })}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 4 }}>
                    <span className="hint" style={{ fontSize: 11 }}>
                      Showing {requestsMeta.total ? (requestsMeta.page - 1) * requestsMeta.pageSize + 1 : 0}–
                      {Math.min(requestsMeta.page * requestsMeta.pageSize, requestsMeta.total)} of {requestsMeta.total}
                    </span>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <button
                        type="button"
                        className="ghost"
                        disabled={requestsPage <= 1 || loadingRequests}
                        onClick={() => setRequestsPage((current) => Math.max(1, current - 1))}
                        style={{ fontSize: 11, padding: '2px 6px' }}
                      >
                        Prev
                      </button>
                      <span className="hint" style={{ fontSize: 11 }}>
                        {requestsPage} / {Math.max(1, Math.ceil(requestsMeta.total / (requestsMeta.pageSize || 50)))}
                      </span>
                      <button
                        type="button"
                        className="ghost"
                        disabled={
                          requestsPage * (requestsMeta.pageSize || 50) >= requestsMeta.total ||
                          loadingRequests
                        }
                        onClick={() => setRequestsPage((current) => current + 1)}
                        style={{ fontSize: 11, padding: '2px 6px' }}
                      >
                        Next
                      </button>
                    </div>
                  </div>
                </div>

                {/* Request / Response Details Pane */}
                <div
                  style={{
                    background: 'rgba(19, 23, 34, 0.75)',
                    border: '1px solid rgba(255, 255, 255, 0.08)',
                    borderRadius: 10,
                    padding: 16,
                  }}
                >
                  {selectedRequestDetail ? (
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10, flexWrap: 'wrap', marginBottom: 14 }}>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: '1 1 320px' }}>
                          <span
                            style={{
                              fontFamily: 'monospace',
                              fontWeight: 700,
                              fontSize: 12,
                              padding: '3px 7px',
                              borderRadius: 4,
                              background: 'rgba(16, 185, 129, 0.2)',
                              color: '#34d399',
                              flexShrink: 0,
                            }}
                          >
                            {selectedRequestDetail.http_method}
                          </span>
                          <code style={{ fontSize: 12.5, color: '#f8fafc', lineHeight: 1.45, wordBreak: 'break-all', overflowWrap: 'anywhere' }}>
                            {selectedRequestDetail.endpoint_url}
                          </code>
                        </div>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span className="hint">
                            Status: <strong style={{ color: selectedRequestDetail.http_status_code == null ? '#94a3b8' : selectedRequestDetail.http_status_code < 400 ? '#34d399' : '#f87171' }}>{selectedRequestDetail.http_status_code ?? '—'}</strong>
                          </span>
                          <span className="hint">
                            Latency: <strong>{selectedRequestDetail.duration_ms ? `${Math.round(selectedRequestDetail.duration_ms)}ms` : '—'}</strong>
                          </span>
                        </div>
                      </div>

                      {/* Request Headers */}
                      <div style={{ marginBottom: 14 }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                          <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
                            Request Headers (Sanitized)
                          </span>
                          <button
                            type="button"
                            className="ghost"
                            onClick={() => copyText(selectedRequestDetail.request_headers, 'req_h')}
                            style={{ fontSize: 11, padding: '2px 6px' }}
                          >
                            {copiedPayload === 'req_h' ? '✓ Copied' : 'Copy'}
                          </button>
                        </div>
                        <pre
                          style={{
                            margin: 0,
                            padding: 10,
                            borderRadius: 6,
                            background: 'rgba(0,0,0,0.3)',
                            border: '1px solid rgba(255,255,255,0.05)',
                            fontSize: 11.5,
                            fontFamily: 'monospace',
                            color: '#94a3b8',
                            maxHeight: 120,
                            overflowY: 'auto',
                          }}
                        >
                          {JSON.stringify(selectedRequestDetail.request_headers || {}, null, 2)}
                        </pre>
                      </div>

                      {/* Request Body */}
                      <div style={{ marginBottom: 14 }}>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                          <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
                            Request Payload
                          </span>
                          <button
                            type="button"
                            className="ghost"
                            onClick={() => copyText(selectedRequestDetail.request_payload, 'req_b')}
                            style={{ fontSize: 11, padding: '2px 6px' }}
                          >
                            {copiedPayload === 'req_b' ? '✓ Copied' : 'Copy'}
                          </button>
                        </div>
                        {typeof selectedRequestDetail.request_payload === 'object' && selectedRequestDetail.request_payload !== null ? (
                          <div style={{ background: 'rgba(0,0,0,0.3)', padding: 10, borderRadius: 6, border: '1px solid rgba(255,255,255,0.05)', maxHeight: 220, overflowY: 'auto' }}>
                            <JsonTree value={selectedRequestDetail.request_payload} search={searchHighlight} defaultExpandDepth={searchHighlight ? 10 : 3} allowInsert={false} />
                          </div>
                        ) : (
                          <pre
                            style={{
                              margin: 0,
                              padding: 10,
                              borderRadius: 6,
                              background: 'rgba(0,0,0,0.3)',
                              border: '1px solid rgba(255,255,255,0.05)',
                              fontSize: 11.5,
                              fontFamily: 'monospace',
                              color: '#cbd5e1',
                              maxHeight: 180,
                              overflowY: 'auto',
                            }}
                          >
                            {selectedRequestDetail.request_payload || '—'}
                          </pre>
                        )}
                      </div>

                      {/* Response Payload */}
                      <div>
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 4 }}>
                          <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--text-muted)', textTransform: 'uppercase' }}>
                            Response Payload
                          </span>
                          <button
                            type="button"
                            className="ghost"
                            onClick={() => copyText(selectedRequestDetail.response_payload, 'res_b')}
                            style={{ fontSize: 11, padding: '2px 6px' }}
                          >
                            {copiedPayload === 'res_b' ? '✓ Copied' : 'Copy'}
                          </button>
                        </div>
                        {typeof selectedRequestDetail.response_payload === 'object' && selectedRequestDetail.response_payload !== null ? (
                          <div style={{ background: 'rgba(0,0,0,0.3)', padding: 10, borderRadius: 6, border: '1px solid rgba(255,255,255,0.05)', maxHeight: 260, overflowY: 'auto' }}>
                            <JsonTree value={selectedRequestDetail.response_payload} search={searchHighlight} defaultExpandDepth={searchHighlight ? 10 : 3} allowInsert={false} />
                          </div>
                        ) : (
                          <pre
                            style={{
                              margin: 0,
                              padding: 10,
                              borderRadius: 6,
                              background: 'rgba(0,0,0,0.3)',
                              border: '1px solid rgba(255,255,255,0.05)',
                              fontSize: 11.5,
                              fontFamily: 'monospace',
                              color: '#cbd5e1',
                              maxHeight: 220,
                              overflowY: 'auto',
                            }}
                          >
                            {selectedRequestDetail.response_payload || '—'}
                          </pre>
                        )}
                      </div>
                    </div>
                  ) : (
                    <div style={{ textAlign: 'center', padding: 24, color: 'var(--text-muted)' }}>
                      Select a request on the left to inspect outbound network payloads and headers.
                    </div>
                  )}
                </div>
              </div>
            )}
          </div>
        )}

        {/* Tab 4: Retry History */}
        {tab === 'retries' && (
          <div>
            {loadingRetries ? (
              <LoadingSkeleton rows={4} />
            ) : retryHistory.length === 0 ? (
              <div style={{ padding: '32px 16px', textAlign: 'center', background: 'var(--panel-2)', borderRadius: 10, border: '1px solid var(--border)' }}>
                <h4 style={{ margin: '0 0 6px', fontSize: 14 }}>No Prior Retry Attempts</h4>
                <p className="hint" style={{ margin: 0, fontSize: 12.5 }}>
                  This execution was triggered directly as attempt #1.
                </p>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {retryHistory.map((rh) => (
                  <div
                    key={rh.id}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '12px 16px',
                      background: 'rgba(255,255,255,0.03)',
                      border: '1px solid rgba(255,255,255,0.07)',
                      borderRadius: 8,
                    }}
                  >
                    <div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                        <span style={{ fontWeight: 700, fontSize: 12.5, color: '#f8fafc' }}>
                          Attempt #{rh.attempt_number}
                        </span>
                        <span className={`status-label status-${rh.status || 'unknown'}`}>
                          {rh.status || 'retrying'}
                        </span>
                        <code style={{ fontSize: 11, color: '#94a3b8' }}>{rh.execution_id}</code>
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--text-muted)' }}>
                        Triggered by {rh.triggered_by || 'system'} · {fmtTime(rh.created_at)}
                        {rh.retry_reason && ` · Note: "${rh.retry_reason}"`}
                      </div>
                    </div>
                    <div>
                      <button
                        type="button"
                        className="ghost"
                        onClick={() => navigate(`/executions/${rh.execution_id}`)}
                        style={{ fontSize: 12 }}
                      >
                        Inspect Attempt →
                      </button>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}

        {/* Tab 5: Raw Trace JSON */}
        {tab === 'trace' && (
          <div className="trace-view">
            <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 8 }}>
              <button
                type="button"
                className="ghost"
                onClick={() => copyText(rawTraceRows, 'trace')}
                style={{ fontSize: 12 }}
              >
                {copiedPayload === 'trace' ? '✓ Copied Trace' : 'Copy Trace JSON'}
              </button>
            </div>
            {rawTraceLoading ? (
              <LoadingSkeleton rows={5} />
            ) : rawTraceError ? (
              <div className="banner-inline err">{rawTraceError}</div>
            ) : (
              <>
                {rawTracePagination?.has_more && (
                  <div className="banner-inline info" style={{ marginBottom: 8, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 10 }}>
                    <span>
                      Showing first {rawTracePagination.limit?.toLocaleString()} of {rawTracePagination.total?.toLocaleString()} trace steps.
                      {rawTraceAll ? ' Use Export for the complete trace.' : ''}
                    </span>
                    {!rawTraceAll && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => setRawTraceAll(true)}
                        style={{ flexShrink: 0 }}
                      >
                        Load all steps
                      </button>
                    )}
                  </div>
                )}
                <div style={{ background: 'rgba(0,0,0,0.3)', padding: 14, borderRadius: 8, maxHeight: 600, overflowY: 'auto', border: '1px solid rgba(255,255,255,0.06)' }}>
                  <JsonTree value={rawTraceRows} search={searchHighlight} defaultExpandDepth={searchHighlight ? 10 : 3} allowInsert={false} />
                </div>
              </>
            )}
          </div>
        )}
      </div>

      {/* Retry Confirmation Modal */}
      {retryModalOpen && (
        <div
          className="modal-backdrop"
          onClick={() => setRetryModalOpen(false)}
          style={{
            position: 'fixed',
            inset: 0,
            background: 'rgba(0,0,0,0.7)',
            backdropFilter: 'blur(4px)',
            display: 'grid',
            placeItems: 'center',
            zIndex: 1000,
          }}
        >
          <div
            className="modal-content"
            onClick={(e) => e.stopPropagation()}
            style={{
              width: '100%',
              maxWidth: 480,
              background: '#0f172a',
              border: '1px solid rgba(255,255,255,0.12)',
              borderRadius: 14,
              padding: 24,
              boxShadow: '0 20px 40px rgba(0,0,0,0.6)',
            }}
          >
            <h3 style={{ margin: '0 0 10px', fontSize: 16, color: '#f8fafc' }}>
              Confirm Workflow Re-Execution
            </h3>
            <p style={{ margin: '0 0 14px', fontSize: 13, color: '#94a3b8', lineHeight: 1.5 }}>
              You are about to re-trigger this execution with original parameters. An idempotency token will be dispatched to prevent duplicate upstream submissions.
            </p>

            <div style={{ marginBottom: 14 }}>
              <label style={{ display: 'block', fontSize: 11.5, fontWeight: 600, color: '#cbd5e1', marginBottom: 6 }}>
                Retry Reason / Operational Note (Optional)
              </label>
              <input
                type="text"
                placeholder="e.g. Downstream endpoint recovered; manual re-trigger"
                value={retryReason}
                onChange={(e) => setRetryReason(e.target.value)}
                style={{
                  width: '100%',
                  padding: '8px 10px',
                  fontSize: 12.5,
                  background: 'rgba(255,255,255,0.04)',
                  border: '1px solid rgba(255,255,255,0.1)',
                  borderRadius: 6,
                  color: '#f8fafc',
                }}
              />
            </div>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 20 }}>
              <button
                type="button"
                className="ghost"
                onClick={() => setRetryModalOpen(false)}
                disabled={retrying}
              >
                Cancel
              </button>
              <button
                type="button"
                className="primary"
                onClick={handleConfirmRetry}
                disabled={retrying}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                {retrying ? (
                  <>
                    <span className="spinner-sm" />
                    <span>Launching…</span>
                  </>
                ) : (
                  <span>Launch Retry Run</span>
                )}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
