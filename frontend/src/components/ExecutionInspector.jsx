// ExecutionInspector (Phase 13): the workflow debugger.
//
// Tabs:
//   Timeline — span chart of the run (click a bar to inspect the step)
//   Steps    — chronological list with inline detail for the selection
//   Compare  — diff this execution against another of the same workflow
//
// Header actions: full replay, AI explain (failures), close.
// Step-level "Retry from here" lives in StepDetail and hits the safe
// node-retry endpoint (upstream outputs are seeded, never re-run).

import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useExecutionStore } from '../stores/executionStore'
import { useWorkflowStore } from '../stores/workflowStore'
import { api } from '../api'
import ExecutionTimeline from './ExecutionTimeline'
import StepDetail from './StepDetail'
import ExecutionCompare from './ExecutionCompare'
import Status from './shared/Status'

function fmtDuration(ms) {
  if (ms == null) return ''
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(1)}s`
}

function fmtTime(iso) {
  if (!iso) return ''
  return new Date(iso).toLocaleTimeString()
}

const STEP_ICON = {
  success: '✓',
  completed: '✓',
  failed: '✕',
  error: '✕',
  running: '⋯',
  queued: '⋯',
  pending: '○',
  waiting: '⏸',
  waiting_approval: '⏸',
  paused: '⏸',
  skipped: '↷',
  cancelled: '⊘',
  retry: '↻',
  idle: '○',
}

export default function ExecutionInspector({ onClose }) {
  const executionId = useExecutionStore((s) => s.executionId)
  const status = useExecutionStore((s) => s.status)
  const nodeStatuses = useExecutionStore((s) => s.nodeStatuses)
  const trace = useExecutionStore((s) => s.trace)
  const startedAt = useExecutionStore((s) => s.startedAt)
  const finishedAt = useExecutionStore((s) => s.finishedAt)
  const version = useExecutionStore((s) => s.version)
  const error = useExecutionStore((s) => s.error)
  const pauseState = useExecutionStore((s) => s.pauseState)
  const approval = useExecutionStore((s) => s.approval)
  const results = useExecutionStore((s) => s.results)
  const retry = useExecutionStore((s) => s.retry)
  const clear = useExecutionStore((s) => s.clear)
  const nodeNamesKey = useWorkflowStore((s) => s.nodes.map((n) => `${n.id}:${n.data?.node?.id || ''}`).join('|'))
  const workflowNodes = useWorkflowStore((s) => s.nodes)
  const workflow = useWorkflowStore((s) => s.workflow)
  const workflowActive = Boolean(workflow?.active)
  const run = useExecutionStore((s) => s.run)
  const running = useExecutionStore((s) => s.running)
  const loadExecution = useExecutionStore((s) => s.load)
  const ensureTrace = useExecutionStore((s) => s.ensureTrace)

  const [explain, setExplain] = useState(null)
  const [explaining, setExplaining] = useState(false)
  const [tab, setTab] = useState('timeline')
  const [selectedStepId, setSelectedStepId] = useState(null)
  const [recentExecutions, setRecentExecutions] = useState([])
  const [loadingRecent, setLoadingRecent] = useState(false)
  const [exportMenuOpen, setExportMenuOpen] = useState(false)
  const [copiedId, setCopiedId] = useState(false)
  const [stepLimit, setStepLimit] = useState(150)
  const exportMenuRef = useRef(null)

  function handleCopyExecId(e) {
    e?.stopPropagation?.()
    if (!executionId) return
    navigator.clipboard?.writeText(executionId)
    setCopiedId(true)
    setTimeout(() => setCopiedId(false), 1800)
  }

  // The console mounts only when the debugger drawer opens; hydrate the
  // execution's trace then instead of during workflow editor startup.
  useEffect(() => {
    if (executionId && ensureTrace) ensureTrace()
  }, [executionId, ensureTrace])

  // Sibling executions for the compare picker.
  const [siblings, setSiblings] = useState([])
  const [compareWith, setCompareWith] = useState('')
  const [compareData, setCompareData] = useState(null)

  // Fetch recent executions when no active run is loaded
  useEffect(() => {
    if (executionId || !workflow?.id) return
    setLoadingRecent(true)
    let alive = true
    api
      .listExecutions({ workflowId: workflow.id, pageSize: 15 })
      .then(({ data }) => {
        if (alive) setRecentExecutions(Array.isArray(data) ? data : [])
      })
      .catch(() => {
        if (alive) setRecentExecutions([])
      })
      .finally(() => {
        if (alive) setLoadingRecent(false)
      })
    return () => {
      alive = false
    }
  }, [executionId, workflow?.id])

  const nameOf = useMemo(() => {
    void nodeNamesKey
    const rawNodes = useWorkflowStore.getState().nodes
    const byId = new Map(rawNodes.map((n) => [n.id, n.data?.node?.id]))
    return (nodeId) => byId.get(nodeId) || nodeId
  }, [nodeNamesKey])

  const steps = useMemo(() => (
    trace.length
      ? trace.map((s) => ({ ...s, _name: nameOf(s.node_id) }))
      : Object.entries(nodeStatuses).map(([nodeId, st]) => ({
          node_id: nodeId,
          status: st,
          node_type: '',
          _name: nameOf(nodeId),
        }))
  ), [trace, nodeStatuses, nameOf])

  const visibleSteps = useMemo(
    () => steps.slice(0, stepLimit),
    [steps, stepLimit],
  )

  const selectedStep = useMemo(
    () =>
      steps.find((s) => s.node_id === selectedStepId) ||
      steps.find((s) => s.status === 'error' || s.status === 'failed') ||
      null,
    [steps, selectedStepId],
  )

  const terminal = status === 'success' || status === 'failed' || status === 'cancelled'
  const durationMs =
    startedAt && finishedAt ? new Date(finishedAt) - new Date(startedAt) : null

  // Reuse the execution payload already loaded into the store (masked
  // server-side) instead of re-fetching the same heavy response when the
  // console opens for a terminal run.
  const executionData = useMemo(() => (
    executionId
      ? {
          id: executionId,
          results: results ?? null,
          trace,
          node_statuses: nodeStatuses,
          workflow_data: { nodes: workflowNodes || [] },
        }
      : null
  ), [executionId, results, trace, nodeStatuses, workflowNodes])

  // Reset per-execution UI state when switching runs.
  useEffect(() => {
    setSelectedStepId(null)
    setCompareWith('')
    setCompareData(null)
    setTab('timeline')
    setStepLimit(150)
  }, [executionId])

  useEffect(() => {
    if (!exportMenuOpen) return
    const onPointer = (event) => {
      if (exportMenuRef.current && !exportMenuRef.current.contains(event.target)) {
        setExportMenuOpen(false)
      }
    }
    const onKey = (event) => {
      if (event.key === 'Escape') setExportMenuOpen(false)
    }
    window.addEventListener('pointerdown', onPointer, true)
    window.addEventListener('keydown', onKey, true)
    return () => {
      window.removeEventListener('pointerdown', onPointer, true)
      window.removeEventListener('keydown', onKey, true)
    }
  }, [exportMenuOpen])

  const loadSiblings = useCallback(() => {
    const wfId = useWorkflowStore.getState().workflow?.id
    if (!wfId) return
    api
      .listExecutions({ workflowId: wfId, pageSize: 25 })
      .then(({ data }) => setSiblings(Array.isArray(data) ? data : []))
      .catch(() => setSiblings([]))
  }, [])

  useEffect(() => {
    if (tab === 'compare' && terminal && !siblings.length) loadSiblings()
  }, [tab, terminal, siblings.length, loadSiblings])

  useEffect(() => {
    if (!compareWith) {
      setCompareData(null)
      return
    }
    let alive = true
    api.getExecution(compareWith, false, { traceAll: true }).then((data) => {
      if (alive) setCompareData(data)
    }).catch(() => {})
    return () => {
      alive = false
    }
  }, [compareWith])

  async function onExplain() {
    if (!executionId || explaining) return
    setExplaining(true)
    setExplain(null)
    try {
      const res = await api.explain(executionId)
      setExplain({ ok: true, text: res.explanation })
    } catch (err) {
      setExplain({ ok: false, text: err.message })
    } finally {
      setExplaining(false)
    }
  }

  const onRetryNode = useCallback(
    (nodeId) => {
      if (!executionId) return
      api
        .retry(executionId, nodeId)
        .then(({ execution_id }) => useExecutionStore.getState().load(execution_id))
        .catch((err) => window.alert(`Node retry failed: ${err.message}`))
    },
    [executionId],
  )

  // Empty state when no execution is loaded yet
  if (!executionId) {
    return (
      <aside className="panel inspector debugger">
        <header>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ color: 'var(--accent)' }}>
              <polyline points="4 17 10 11 4 5" />
              <line x1="12" y1="19" x2="20" y2="19" />
            </svg>
            <h2>Console</h2>
          </div>
          <div className="inspector-actions">
            <button type="button" className="ghost" onClick={onClose || clear} title="Close Console" style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 28, height: 28, padding: 0 }}>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        </header>

        <div style={{ padding: '16px 14px', display: 'flex', flexDirection: 'column', gap: 16, overflowY: 'auto', flex: 1 }}>
          <div style={{ background: 'rgba(255,255,255,0.02)', border: '1px solid var(--border)', borderRadius: 10, padding: 18, textAlign: 'center' }}>
            <div style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center', width: 44, height: 44, borderRadius: '50%', background: 'rgba(16, 185, 129, 0.12)', color: 'var(--accent)', marginBottom: 10 }}>
              <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="4 17 10 11 4 5" />
                <line x1="12" y1="19" x2="20" y2="19" />
              </svg>
            </div>
            <h4 style={{ margin: '0 0 6px', fontSize: 14, fontWeight: 600 }}>No Active Execution</h4>
            <p style={{ margin: 0, fontSize: 12.5, color: 'var(--muted)', lineHeight: 1.5 }}>
              Run your workflow to trace real-time execution steps, console outputs, and debug errors.
            </p>
            <button
              className="primary"
              disabled={running || !workflow?.id || workflowActive}
              onClick={() => {
                if (workflow?.id && !workflowActive) run(workflow.id)
              }}
              title={
                workflowActive
                  ? 'Workflow is active — deactivate it to run manually'
                  : 'Run workflow manually once'
              }
              style={{ marginTop: 14, display: 'inline-flex', alignItems: 'center', gap: 6, marginInline: 'auto' }}
            >
              {running ? (
                <>
                  <span className="spinner-sm" />
                  <span>Running…</span>
                </>
              ) : (
                <>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="currentColor">
                    <polygon points="5 3 19 12 5 21 5 3" />
                  </svg>
                  <span>Run Workflow</span>
                </>
              )}
            </button>
          </div>

          {loadingRecent ? (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', padding: 24, gap: 8, color: 'var(--muted)', fontSize: 13 }}>
              <span className="spinner" />
              <span>Loading past executions…</span>
            </div>
          ) : recentExecutions.length > 0 ? (
            <div>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
                <span style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)', textTransform: 'uppercase', letterSpacing: '0.6px' }}>
                  Past Executions ({recentExecutions.length})
                </span>
                <span style={{ fontSize: 11, color: 'var(--muted)' }}>Click to trace</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {recentExecutions.map((exec) => (
                  <button
                    key={exec.id}
                    type="button"
                    onClick={() => loadExecution(exec.id)}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'space-between',
                      padding: '9px 12px',
                      background: 'var(--panel-2)',
                      border: '1px solid var(--border)',
                      borderRadius: 7,
                      color: 'var(--text)',
                      cursor: 'pointer',
                      fontSize: 12.5,
                      textAlign: 'left',
                      transition: 'all 0.12s ease',
                    }}
                    onMouseEnter={(e) => { e.currentTarget.style.borderColor = 'var(--accent)' }}
                    onMouseLeave={(e) => { e.currentTarget.style.borderColor = 'var(--border)' }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span className={`status-dot status-${exec.status}`} />
                      <span style={{ fontFamily: 'monospace', fontSize: 12, fontWeight: 600 }}>#{exec.id.slice(-6)}</span>
                      <span style={{ fontSize: 11, color: 'var(--muted)' }}>{exec.trigger_type || 'manual'}</span>
                    </div>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      <span style={{ fontSize: 11, color: 'var(--muted)' }}>{fmtTime(exec.started_at)}</span>
                      <span
                        style={{
                          fontSize: 11,
                          fontWeight: 600,
                          textTransform: 'capitalize',
                          color: exec.status === 'success' ? 'var(--green)' : exec.status === 'failed' ? 'var(--red)' : 'var(--muted)',
                        }}
                      >
                        {exec.status}
                      </span>
                    </div>
                  </button>
                ))}
              </div>
            </div>
          ) : null}
        </div>
      </aside>
    )
  }

  const basePayload = executionData
    ? {
        id: executionId,
        trace,
        node_statuses: nodeStatuses,
        results: results || {},
      }
    : null

  return (
    <aside className="panel inspector debugger">
      <header>
        <div className="inspector-header-title">
          <div className="inspector-header-icon" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <polyline points="4 17 10 11 4 5" />
              <line x1="12" y1="19" x2="20" y2="19" />
            </svg>
          </div>
          <h2>Console</h2>
        </div>
        <div className="inspector-actions">
          <button className="ghost" onClick={() => clear()} title="View other executions">
            All runs
          </button>
          {status === 'failed' && (
            <button className="ghost" onClick={onExplain} disabled={explaining} title="Ask the AI to explain the failure">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ color: '#ec4899' }}>
                <path d="m12 3-1.912 5.813a2 2 0 0 1-1.275 1.275L3 12l5.813 1.912a2 2 0 0 1 1.275 1.275L12 21l1.912-5.813a2 2 0 0 1 1.275-1.275L21 12l-5.813-1.912a2 2 0 0 1-1.275-1.275L12 3Z" />
              </svg>
              <span>Explain</span>
            </button>
          )}
          {terminal && (
            <button className="ghost" onClick={retry} title="Replay: re-run this exact snapshot with the original input">
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="1 4 1 10 7 10" />
                <path d="M3.51 15a9 9 0 1 0 2.13-9.36L1 10" />
              </svg>
              <span>Replay</span>
            </button>
          )}
          {terminal && (
            <div ref={exportMenuRef} style={{ position: 'relative', display: 'inline-block' }}>
              <button
                className="ghost"
                onClick={() => setExportMenuOpen((o) => !o)}
                title="Export execution audit trace"
              >
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4" />
                  <polyline points="7 10 12 15 17 10" />
                  <line x1="12" y1="15" x2="12" y2="3" />
                </svg>
                <span>Export</span>
              </button>
              {exportMenuOpen && (
                <div
                  style={{
                    position: 'absolute',
                    right: 0,
                    top: '100%',
                    marginTop: 4,
                    zIndex: 100,
                    minWidth: 130,
                    background: 'var(--panel-2, #1e293b)',
                    border: '1px solid var(--border, #334155)',
                    borderRadius: 6,
                    padding: 4,
                    boxShadow: '0 8px 24px rgba(0,0,0,0.5)',
                  }}
                >
                  <button
                    type="button"
                    className="ghost small"
                    style={{ width: '100%', textAlign: 'left', padding: '6px 10px', display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}
                    onClick={() => {
                      setExportMenuOpen(false)
                      api.exportExecution(executionId, 'json')
                    }}
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <polyline points="16 18 22 12 16 6" />
                      <polyline points="8 6 2 12 8 18" />
                    </svg>
                    JSON Trace
                  </button>
                  <button
                    type="button"
                    className="ghost small"
                    style={{ width: '100%', textAlign: 'left', padding: '6px 10px', display: 'flex', alignItems: 'center', gap: 6, fontSize: 12 }}
                    onClick={() => {
                      setExportMenuOpen(false)
                      api.exportExecution(executionId, 'csv')
                    }}
                  >
                    <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <line x1="18" y1="20" x2="18" y2="10" />
                      <line x1="12" y1="20" x2="12" y2="4" />
                      <line x1="6" y1="20" x2="6" y2="14" />
                    </svg>
                    CSV Audit
                  </button>
                </div>
              )}
            </div>
          )}
          <button className="close-btn" onClick={onClose || clear} title="Close Console" aria-label="Close Console">
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        </div>
      </header>

      {status === 'waiting_approval' && (
        <div className="banner-inline info" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <rect x="6" y="4" width="4" height="16" />
            <rect x="14" y="4" width="4" height="16" />
          </svg>
          <span>{pauseState?.message || 'Waiting for a human decision.'} Approve it in Approvals page.</span>
        </div>
      )}
      {approval && (
        <div className="banner-inline ok">
          {approval.approved ? 'Approved' : 'Rejected'} by user #{approval.approved_by}
          {approval.approved_at ? ` · ${new Date(approval.approved_at).toLocaleString()}` : ''}
        </div>
      )}

      <div className="inspector-meta-bar">
        {status && (
          <div className="meta-pill">
            <span className="meta-pill-label">Status</span>
            <Status status={status} live />
          </div>
        )}
        <div
          className="meta-pill interactive"
          onClick={handleCopyExecId}
          title="Click to copy full Execution ID"
        >
          <span className="meta-pill-label">Execution</span>
          <code className="exec-id-code">
            {executionId ? (executionId.length > 20 ? `${executionId.slice(0, 10)}…${executionId.slice(-6)}` : executionId) : '—'}
          </code>
          <span className="meta-copy-indicator" aria-hidden="true">
            {copiedId ? (
              <span className="copied-pill">Copied!</span>
            ) : (
              <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
                <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
              </svg>
            )}
          </span>
        </div>
        {version != null && (
          <div className="meta-pill">
            <span className="meta-pill-label">Version</span>
            <span className="meta-pill-val">v{version}</span>
          </div>
        )}
        {startedAt && (
          <div className="meta-pill">
            <span className="meta-pill-label">Started</span>
            <span className="meta-pill-val">{fmtTime(startedAt)}</span>
          </div>
        )}
        {durationMs != null && (
          <div className="meta-pill">
            <span className="meta-pill-label">Duration</span>
            <span className="meta-pill-val duration-val">{fmtDuration(durationMs)}</span>
          </div>
        )}
      </div>

      {error && (
        <div className="inspector-error-card" role="alert">
          <div className="iec-top">
            <div className="iec-badge-group">
              <span className="iec-icon-wrap" aria-hidden="true">
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
                  <line x1="12" y1="9" x2="12" y2="13" />
                  <line x1="12" y1="17" x2="12.01" y2="17" />
                </svg>
              </span>
              <span className="iec-code">{error.code || 'EXECUTION_FAILED'}</span>
              {error.node_id && (
                <span className="iec-node-tag" title="Failing node id">
                  {nameOf(error.node_id) || error.node_id}
                </span>
              )}
            </div>
          </div>
          <div className="iec-body">
            {error.message || JSON.stringify(error)}
          </div>
          {(error.details || (Array.isArray(error.issues) && error.issues.length > 0)) && (
            <details className="iec-details">
              <summary>
                <span>Technical details</span>
              </summary>
              <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 4 }}>
                <button
                  type="button"
                  className="ghost small iec-copy-btn"
                  onClick={(e) => {
                    e.stopPropagation()
                    const payload = error.details || error.issues
                    navigator.clipboard?.writeText(typeof payload === 'string' ? payload : JSON.stringify(payload, null, 2))
                  }}
                  title="Copy technical details"
                >
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                    <rect width="14" height="14" x="8" y="8" rx="2" ry="2" />
                    <path d="M4 16c-1.1 0-2-.9-2-2V4c0-1.1.9-2 2-2h10c1.1 0 2 .9 2 2" />
                  </svg>
                  <span>Copy</span>
                </button>
              </div>
              <pre className="iec-pre">
                {typeof error.details === 'string'
                  ? error.details
                  : JSON.stringify(error.details || error.issues, null, 2)}
              </pre>
            </details>
          )}
        </div>
      )}

      {explain && (
        <div className={`banner-inline ${explain.ok ? 'info' : 'err'}`}>
          {explain.ok && <strong>AI:</strong>} {explain.text}
        </div>
      )}

      <div className="debug-tabs">
        {['timeline', 'steps', 'compare'].map((t) => (
          <button
            key={t}
            type="button"
            className={`debug-tab ${tab === t ? 'active' : ''}`}
            onClick={() => setTab(t)}
          >
            {t}
          </button>
        ))}
      </div>

      {tab !== 'compare' && (
        <div className={`debug-body ${tab}`}>
          {tab === 'timeline' ? (
            <ExecutionTimeline
              steps={steps}
              selectedId={selectedStep?.node_id}
              onSelect={(s) => setSelectedStepId(s.node_id)}
            />
          ) : (
            <div className="steps">
              {steps.length === 0 && <p className="hint">No steps yet.</p>}
              {visibleSteps.map((s, i) => (
                <button
                  key={`${s.node_id}-${i}`}
                  type="button"
                  className={`step-row step-${s.status} ${selectedStep?.node_id === s.node_id ? 'selected' : ''}`}
                  onClick={() => setSelectedStepId(s.node_id)}
                >
                  <span className={`step-icon status-${s.status || 'unknown'}`}>{STEP_ICON[s.status] || '•'}</span>
                  <span className="step-name">{s._name}</span>
                  <span className="muted">{s.node_type}</span>
                  {Boolean(s.retries) && <span className="step-badge badge-warn">↻{s.retries}</span>}
                  <span className="step-duration">{fmtDuration(s.duration_ms ?? null)}</span>
                </button>
              ))}
              {steps.length > visibleSteps.length && (
                <button
                  type="button"
                  className="ghost small"
                  style={{ marginTop: 8, width: '100%' }}
                  onClick={() => setStepLimit((value) => value + 150)}
                >
                  Show more ({steps.length - visibleSteps.length})
                </button>
              )}
            </div>
          )}
          <StepDetail
            execution={executionData}
            step={selectedStep}
            onRetryNode={onRetryNode}
          />
        </div>
      )}

      {tab === 'compare' && (
        <div className="debug-body compare">
          {!terminal ? (
            <p className="hint">Comparison is available once this run finishes.</p>
          ) : (
            <>
              <label className="cmp-pick">
                Compare with
                <select value={compareWith} onChange={(e) => setCompareWith(e.target.value)}>
                  <option value="">Select an execution…</option>
                  {siblings
                    .filter((h) => h.id !== executionId)
                    .map((h) => (
                      <option key={h.id} value={h.id}>
                        {h.id.slice(-6)} · {h.status} · {fmtTime(h.started_at)}
                      </option>
                    ))}
                </select>
              </label>
              {basePayload ? (
                <ExecutionCompare base={basePayload} cmp={compareData} />
              ) : (
                <p className="hint">Loading this execution…</p>
              )}
            </>
          )}
        </div>
      )}
    </aside>
  )
}
