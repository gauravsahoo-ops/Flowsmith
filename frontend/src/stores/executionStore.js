// executionStore: run a workflow and track live node statuses.
// M5 streams events over a WebSocket (spec 10); if the socket is
// unavailable or dies mid-run, it falls back to 500ms polling.

import { create } from 'zustand'
import { api } from '../api'
import { playChime } from '../utils/soundEffects'
import { useUiStore } from './uiStore'

/**
 * @typedef {Object} NodePreview
 * @property {string} [status] - Node execution status
 * @property {number} [durationMs] - Execution duration in milliseconds
 * @property {number} [inputCount] - Number of input items
 * @property {number} [outputCount] - Number of output items
 * @property {string|null} [note] - Optional note
 * @property {string|null} [error] - Error message if failed
 * @property {number} [_startMs] - Internal: timestamp when node started running
 */

/**
 * @typedef {Object} ExecutionState
 * @property {string|null} executionId - Current execution ID
 * @property {string|null} status - Execution status (running|success|failed|cancelled)
 * @property {Object.<string, string>} nodeStatuses - Map of node ID to status
 * @property {Array} trace - Step-by-step run log
 * @property {string|null} startedAt - Execution start timestamp
 * @property {string|null} finishedAt - Execution finish timestamp
 * @property {number|null} version - Workflow version
 * @property {Object|null} error - Error details
 * @property {boolean} running - Whether execution is currently running
 * @property {Object|null} pauseState - Pause state if paused
 * @property {Object|null} approval - Approval details
 * @property {Object|null} results - Execution results
 * @property {WebSocket|null} socket - Active WebSocket connection
 * @property {number|null} pollTimer - Polling timer ID
 * @property {Object.<string, NodePreview>} runPreview - Per-node preview data
 * @property {Array} history - Past executions list
 * @property {Object} historyMeta - Pagination metadata for history
 * @property {boolean} historyLoading - Whether history is loading
 * @property {string|null} historyError - History loading error
 * @property {Object.<string, NodePreview>} pendingNodeUpdates - Batched node updates awaiting flush
 * @property {number|null} rafBatchHandle - requestAnimationFrame handle for batching
 * @property {number} _pollRetryCount - Internal: consecutive poll failure count
 */

function wsUrl(executionId, ticket) {
  const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
  // Single-use ticket only. Never fall back to a bearer token in the URL —
  // query strings leak into server logs, proxies, and Referer headers.
  return `${proto}//${window.location.host}/api/ws/executions/${executionId}?ticket=${encodeURIComponent(ticket)}`
}

async function fetchWsTicket() {
  try {
    // api.wsTicket() goes through request(), which already unwraps the
    // {data, meta} envelope — the response IS the {ticket, ...} payload.
    // (Reading res.data.ticket here always returned null, silently forcing
    // every run onto the polling fallback with no live node animation.)
    const res = await api.wsTicket()
    return res?.ticket || null
  } catch {
    return null
  }
}

function countItems(payload) {
  if (payload == null) return 0
  if (Array.isArray(payload)) return payload.length
  if (typeof payload === 'object') {
    const values = Object.values(payload)
    if (values.some(Array.isArray)) {
      return values.reduce((sum, v) => sum + (Array.isArray(v) ? v.length : 0), 0)
    }
    return Object.keys(payload).length
  }
  return 0
}

const TERMINAL_EXECUTION_STATUSES = new Set(['success', 'failed', 'cancelled', 'timeout'])

/**
 * Build the per-node canvas preview map from a finished (or partial) trace.
 * @param {Array} trace - Array of trace steps
 * @returns {Object.<string, NodePreview>}
 */
function deriveRunPreview(trace) {
  /** @type {Object.<string, NodePreview>} */
  const out = {}
  for (const step of trace || []) {
    if (!step?.node_id) continue
    const outCount = countItems(step.full_outputs ?? step.outputs)
    const inCount = countItems(step.full_inputs ?? step.inputs)
    out[step.node_id] = {
      status: step.status,
      durationMs: step.duration_ms,
      inputCount: inCount,
      outputCount: outCount,
      note: step.note || null,
      error:
        step.error && typeof step.error !== 'string'
          ? step.error.message || JSON.stringify(step.error)
          : step.error || null,
    }
  }
  return out
}

/**
 * Schedule a batched flush of pending node updates via requestAnimationFrame.
 * @param {Function} set - Zustand set function
 * @param {Function} get - Zustand get function
 */
function scheduleNodeBatch(set, get) {
  if (typeof requestAnimationFrame === 'function') {
    if (get().rafBatchHandle) return
    const handle = requestAnimationFrame(() => {
      set({ rafBatchHandle: null })
      flushNodeBatch(set, get)
    })
    set({ rafBatchHandle: handle })
  } else {
    // Non-browser / test environment: flush synchronously
    flushNodeBatch(set, get)
  }
}

/**
 * Flush all pending node updates to the store in a single state update.
 * @param {Function} set - Zustand set function
 * @param {Function} get - Zustand get function
 */
function flushNodeBatch(set, get) {
  if (get().rafBatchHandle && typeof cancelAnimationFrame === 'function') {
    cancelAnimationFrame(get().rafBatchHandle)
    set({ rafBatchHandle: null })
  }
  const pending = get().pendingNodeUpdates
  const keys = Object.keys(pending)
  if (!keys.length) return
  set({ pendingNodeUpdates: {} })
  set((s) => {
    const nextStatuses = { ...s.nodeStatuses }
    const nextPreview = { ...s.runPreview }
    for (const nid of keys) {
      const item = pending[nid]
      nextStatuses[nid] = item.status
      nextPreview[nid] = {
        ...(nextPreview[nid] || {}),
        ...item,
      }
    }
    return {
      nodeStatuses: nextStatuses,
      runPreview: nextPreview,
    }
  })
}

export const useExecutionStore = create((set, get) => ({
  executionId: null,
  workflowId: null,
  status: null, // running | success | failed | cancelled
  nodeStatuses: {},
  trace: [], // step-by-step run log (M8)
  startedAt: null,
  finishedAt: null,
  version: null,
  error: null,
  running: false,
  pauseState: null,
  approval: null,
  results: null,
  traceLoading: false,
  traceLoaded: false,
  _traceLoadingId: null,
  socket: null,
  pollTimer: null,
  _loadSeq: 0,

  // Phase 12 (premium editor): per-node last-run summary for the canvas
  // previews — {status, durationMs, inputCount, outputCount, error}.
  // Derived once per trace/status change; nodes subscribe per-id.
  runPreview: {},

  // history (M8): past executions list
  history: [],
  historyMeta: { page: 1, pageSize: 25, total: 0 },
  historyLoading: false,
  historyError: null,

  clearNodeError(nodeId) {
    if (!nodeId) return
    const statuses = { ...(get().nodeStatuses || {}) }
    delete statuses[nodeId]
    const preview = { ...(get().runPreview || {}) }
    if (preview[nodeId]) {
      preview[nodeId] = { ...preview[nodeId], status: null, error: null, note: null }
    }
    set({ nodeStatuses: statuses, runPreview: preview, error: null })
  },

  async fetchHistory({ workflowId, page = 1 } = {}) {
    set({ historyLoading: true, historyError: null })
    try {
      const { data, meta } = await api.listExecutions({ workflowId, page, pageSize: 25 })
      set({
        history: data,
        historyMeta: meta || { page: 1, pageSize: 25, total: data.length },
        historyLoading: false,
      })
    } catch (err) {
      set({ historyLoading: false, historyError: err.message })
    }
  },

  async load(id, opts = {}) {
    const expectedWorkflowId = opts?.workflowId || null
    const summaryOnly = Boolean(opts?.summaryOnly)
    // Do not reload a terminal execution when the live monitor polls it.
    // Reloading resets the UI to queued/running and can overwrite the final
    // trace/results with an older snapshot.
    if (get().executionId === id && !get().running && TERMINAL_EXECUTION_STATUSES.has(get().status)) return
    // Open any past (or still-running) execution into the inspector. A
    // workflow switch can start several loads; only the newest may apply.
    const requestId = (get()._loadSeq || 0) + 1
    get().close()
    set({
      _loadSeq: requestId,
      executionId: id,
      workflowId: expectedWorkflowId,
      running: false,
      status: null,
      nodeStatuses: {},
      runPreview: {},
      trace: [],
      startedAt: null,
      finishedAt: null,
      version: null,
      error: null,
      pauseState: null,
      approval: null,
      results: null,
      traceLoading: false,
      traceLoaded: false,
      _traceLoadingId: null,
    })
    let data
    try {
      data = summaryOnly
        ? await api.getExecutionSummary(id)
        : await api.getExecution(id, false, { traceAll: true })
    } catch (err) {
      if (get()._loadSeq !== requestId) return
      set({ status: 'failed', error: { code: 'LOAD_FAILED', message: err.message } })
      return
    }
    if (get()._loadSeq !== requestId) return
    if (expectedWorkflowId && data.workflow_id && data.workflow_id !== expectedWorkflowId) return
    const currentStatus = get().status
    if (TERMINAL_EXECUTION_STATUSES.has(currentStatus) && !TERMINAL_EXECUTION_STATUSES.has(data.status)) {
      // A slow initial GET must not overwrite a terminal WebSocket event with
      // its older queued/running snapshot.
      return
    }
    const live = data.status === 'running' || data.status === 'cancelling' || data.status === 'queued'
    const existingTrace = get().trace || []
    const preserveLoadedTrace = summaryOnly && get().traceLoaded && existingTrace.length > 0
    const nextTrace = preserveLoadedTrace ? existingTrace : (data.trace || [])
    const summaryPreview = summaryOnly && data.run_preview && typeof data.run_preview === 'object'
      ? data.run_preview
      : null
    set({
      workflowId: data.workflow_id || expectedWorkflowId || null,
      status: data.status,
      nodeStatuses: data.node_statuses || {},
      trace: nextTrace,
      runPreview: preserveLoadedTrace
        ? get().runPreview
        : (summaryPreview || deriveRunPreview(nextTrace)),
      startedAt: data.started_at,
      finishedAt: data.finished_at,
      version: data.workflow_version,
      error: data.error,
      pauseState: data.pause_state || null,
      approval: data.results?.approval || null,
      results: data.results || null,
      running: live,
      traceLoaded: summaryOnly ? preserveLoadedTrace : true,
      traceLoading: false,
      _traceLoadingId: null,
    })
    if (live) get().connect(id)
    else if (
      !summaryOnly
      && !(data.trace || []).length
      && !Object.keys(data.node_statuses || {}).length
      && !data.error
    ) {
      // The execution is terminal but its trace/results commit may not have
      // landed yet (large outputs can take seconds). Keep polling for it.
      set({ traceLoading: true })
      setTimeout(() => {
        if (get().executionId === id && get()._loadSeq === requestId) get().loadTrace(id, 30, requestId)
      }, 500)
    }
  },

  // Workflow editor hydration uses the compact summary (no multi-MB trace).
  // Trace payloads are loaded only when a log/debug surface opens.
  async ensureTrace(id = null) {
    const targetId = id || get().executionId
    if (!targetId || get().executionId !== targetId) return
    if (get().traceLoaded) return
    if (get().running) return
    if (get()._traceLoadingId === targetId) return
    const seq = get()._loadSeq
    set({ traceLoading: true, _traceLoadingId: targetId })
    try {
      const result = await api.getExecutionTrace(targetId, { all: true })
      if (get().executionId !== targetId || get()._loadSeq !== seq) return
      const trace = Array.isArray(result?.steps) ? result.steps : []
      set({
        trace,
        runPreview: deriveRunPreview(trace),
        traceLoaded: true,
        traceLoading: false,
        _traceLoadingId: null,
      })
    } catch {
      if (get().executionId === targetId && get()._loadSeq === seq) {
        set({ traceLoading: false, _traceLoadingId: null })
      }
    }
  },

  async run(workflowId) {
    const requestId = (get()._loadSeq || 0) + 1
    get().close()
    set({
      _loadSeq: requestId,
      workflowId: workflowId || null,
      running: true,
      status: 'running',
      nodeStatuses: {},
      runPreview: {},
      trace: [],
      startedAt: null,
      finishedAt: null,
      version: null,
      error: null,
      pauseState: null,
      approval: null,
      results: null,
      traceLoading: false,
      traceLoaded: false,
      _traceLoadingId: null,
      _pollRetryCount: 0,
    })
    try {
      const { execution_id } = await api.run(workflowId)
      if (get()._loadSeq !== requestId) return
      set({ executionId: execution_id })
      get().connect(execution_id)
    } catch (err) {
      if (get()._loadSeq !== requestId) return
      set({ running: false, status: 'failed', error: err.message })
      if (useUiStore.getState().soundEffects) {
        playChime('error')
      }
    }
  },

  async retry() {
    const { executionId } = get()
    if (!executionId) return
    const requestId = (get()._loadSeq || 0) + 1
    get().close()
    set({
      _loadSeq: requestId,
      running: true,
      status: 'running',
      nodeStatuses: {},
      runPreview: {},
      trace: [],
      startedAt: null,
      finishedAt: null,
      version: null,
      error: null,
      pauseState: null,
      approval: null,
      results: null,
      traceLoading: false,
      traceLoaded: false,
      _traceLoadingId: null,
    })
    try {
      const { execution_id } = await api.retry(executionId)
      if (get()._loadSeq !== requestId) return
      set({ executionId: execution_id })
      get().connect(execution_id)
    } catch (err) {
      if (get()._loadSeq !== requestId) return
      set({ running: false, status: 'failed', error: err.message })
    }
  },

  clear() {
    get().close()
    set({
      _loadSeq: (get()._loadSeq || 0) + 1,
      executionId: null,
      workflowId: null,
      status: null,
      nodeStatuses: {},
      runPreview: {},
      trace: [],
      startedAt: null,
      finishedAt: null,
      version: null,
      error: null,
      running: false,
      results: null,
      traceLoading: false,
      traceLoaded: false,
      _traceLoadingId: null,
      pauseState: null,
      approval: null,
    })
  },

  connect(id) {
    get().close()
    const seq = (get()._connectSeq || 0) + 1
    set({ _connectSeq: seq, executionId: id })
      ; (async () => {
        const ticket = await fetchWsTicket()
        if (get()._connectSeq !== seq) return // superseded by close()/newer connect
        if (!ticket) {
          // No WS ticket available — degrade to HTTP polling rather than
          // putting a token in the URL.
          get().schedulePoll(id)
          return
        }
        let socket
        try {
          socket = new WebSocket(wsUrl(id, ticket))
        } catch {
          get().schedulePoll(id)
          return
        }
        socket.onmessage = (msg) => get().onEvent(id, msg)
        socket.onerror = () => get().fallback(id)
        socket.onclose = (e) => {
          if (get().running || (e.code !== 1000 && e.code !== 1005)) {
            get().fallback(id)
          }
        }
        if (get()._connectSeq !== seq) {
          try {
            socket.close()
          } catch {
            /* noop */
          }
          return
        }
        set({ socket })
      })()
  },

  fallback(id) {
    set({ socket: null })
    if (
      get().executionId === id &&
      get().running &&
      (get().status === 'running' || get().status === 'queued' || get().status === 'cancelling' || get().status === null)
    ) {
      get().schedulePoll(id)
    }
  },

  onEvent(id, msg) {
    if (get().executionId !== id) return
    let ev
    try {
      ev = JSON.parse(msg.data)
    } catch {
      return // malformed message, ignore
    }
    if (ev.type === 'execution.terminal') {
      const seq = get()._loadSeq
      const batchHandle = get().rafBatchHandle
      if (batchHandle && typeof cancelAnimationFrame === 'function') {
        cancelAnimationFrame(batchHandle)
        set({ rafBatchHandle: null })
      }
      flushNodeBatch(set, get)
      set({ status: ev.status, error: ev.error || null, running: false, traceLoading: !ev.error })
      get().close()
      if (useUiStore.getState().soundEffects) {
        playChime(ev.status === 'success' ? 'success' : 'error')
      }
      // Fetch authoritative trace immediately once terminal commit has landed.
      if (get().executionId === id && get()._loadSeq === seq) get().loadTrace(id, 30, seq)
      return
    }
    if (ev.event === 'node.progress' && ev.node_id) {
      const processed = Number(ev.processed || 0)
      const total = Number(ev.total || 0)
      const currentPreview = get().runPreview[ev.node_id] || {}
      const progressNote = total > 0 ? `Processing ${processed}/${total} items...` : (ev.note || currentPreview.note || null)
      set({
        runPreview: {
          ...get().runPreview,
          [ev.node_id]: {
            ...currentPreview,
            status: 'running',
            note: progressNote,
          },
        },
      })
      return
    }
    // Live step stream: append the full step payload as soon as the engine
    // records it (inputs, outputs, duration, retries, item metadata). The
    // terminal loadTrace replaces this with the authoritative trace.
    const step = ev.step
    if (step && step.node_id) {
      const stepId = step.step_id || `${step.node_id}:${get().trace.length}`
      const already = get().trace.some((item) => item.step_id === stepId)
      if (!already) {
        const preview = {
          ...(get().runPreview[step.node_id] || {}),
          status: step.status || ev.status,
          durationMs: step.duration_ms,
          inputCount: countItems(step.full_inputs ?? step.inputs),
          outputCount: countItems(step.full_outputs ?? step.outputs),
          note: step.note || null,
          error:
            step.error && typeof step.error !== 'string'
              ? step.error.message || JSON.stringify(step.error)
              : step.error || null,
        }
        set({
          trace: [...get().trace, { ...step, step_id: stepId }],
          runPreview: { ...get().runPreview, [step.node_id]: preview },
        })
      }
    }

    const { node_id, status } = ev
    if (node_id && status) {
      const now = Date.now()
      const currentPreview = get().runPreview[node_id] || {}
      const durationMs = (status === 'success' || status === 'error' || status === 'failed')
        ? (currentPreview._startMs ? now - currentPreview._startMs : currentPreview.durationMs || 0)
        : currentPreview.durationMs || 0

      set({
        pendingNodeUpdates: {
          ...get().pendingNodeUpdates,
          [node_id]: {
            status,
            durationMs: Math.round(durationMs),
            _startMs: status === 'running' ? now : currentPreview._startMs,
            error:
              ev.error && typeof ev.error !== 'string'
                ? ev.error.message || JSON.stringify(ev.error)
                : (ev.error || currentPreview.error || null),
          },
        },
      })
      scheduleNodeBatch(set, get)
    }
  },

  async loadTrace(id, retries = 30, expectedSeq = null) {
    const seq = expectedSeq ?? get()._loadSeq
    if (get().executionId !== id || get()._loadSeq !== seq) return
    try {
      const data = await api.getExecution(id, false, { traceAll: true })
      if (get().executionId !== id || get()._loadSeq !== seq) return
      const currentStatus = get().status
      if (TERMINAL_EXECUTION_STATUSES.has(currentStatus) && !TERMINAL_EXECUTION_STATUSES.has(data.status)) {
        if (retries > 0) {
          await new Promise((r) => setTimeout(r, 150))
          return get().loadTrace(id, retries - 1, seq)
        }
        set({ traceLoading: false })
        return
      }
      // If the trace is empty but we expect data (execution is terminal),
      // retry — a large results/trace commit may still be landing.
      const hasTrace = Array.isArray(data.trace) && data.trace.length > 0
      if (!hasTrace && (get().trace || []).length > 0) return
      const isTerminal = data.status === 'success' || data.status === 'failed' || data.status === 'cancelled' || data.status === 'timeout'
      if (!hasTrace && isTerminal && retries > 0) {
        await new Promise((r) => setTimeout(r, 200))
        return get().loadTrace(id, retries - 1, seq)
      }
      set({
        trace: data.trace || [],
        runPreview: deriveRunPreview(data.trace || []),
        startedAt: data.started_at,
        finishedAt: data.finished_at,
        version: data.workflow_version,
        nodeStatuses: data.node_statuses || {},
        results: data.results || null,
        approval: data.results?.approval || null,
        traceLoading: false,
        traceLoaded: true,
        _traceLoadingId: null,
      })
    } catch {
      // the poll fallback keeps retrying
      set({ traceLoading: false })
    }
  },

  async cancel() {
    const { executionId } = get()
    if (!executionId) return
    try {
      set({ status: 'cancelling' })
      const res = await api.cancel(executionId)
      if (get().executionId !== executionId) return
      const data = res?.data || res
      if (data?.status === 'cancelled') {
        const batchHandle = get().rafBatchHandle
        if (batchHandle && typeof cancelAnimationFrame === 'function') {
          cancelAnimationFrame(batchHandle)
          set({ rafBatchHandle: null })
        }
        set({ status: 'cancelled', running: false, pollTimer: null })
        get().loadTrace(executionId)
      } else {
        get().poll(executionId)
      }
    } catch {
      // already finished or error; the stream/poll picks up the real status
      if (get().executionId === executionId) get().poll(executionId)
    }
  },

  async poll(id, expectedSeq = null) {
    const seq = expectedSeq ?? get()._loadSeq
    if (get().executionId !== id || get()._loadSeq !== seq) return
    try {
      const data = await api.getExecution(id)
      if (get().executionId !== id || get()._loadSeq !== seq) return
      const currentStatus = get().status
      if (TERMINAL_EXECUTION_STATUSES.has(currentStatus) && !TERMINAL_EXECUTION_STATUSES.has(data.status)) {
        return
      }
      const live = data.status === 'running' || data.status === 'cancelling' || data.status === 'queued'
      const existingTrace = get().trace || []
      const nextTrace = (Array.isArray(data.trace) && data.trace.length > 0)
        ? data.trace
        : (live ? existingTrace : (data.trace || []))
      const existingStatuses = get().nodeStatuses || {}
      const incomingStatuses = data.node_statuses || {}
      const nextStatuses = (live && Object.keys(incomingStatuses).length === 0)
        ? existingStatuses
        : (live ? { ...existingStatuses, ...incomingStatuses } : incomingStatuses)
      const nextPreview = nextTrace.length > 0
        ? deriveRunPreview(nextTrace)
        : (live ? get().runPreview : {})

      set({
        workflowId: data.workflow_id || get().workflowId || null,
        status: data.status,
        nodeStatuses: nextStatuses,
        trace: nextTrace,
        runPreview: nextPreview,
        startedAt: data.started_at,
        finishedAt: data.finished_at,
        version: data.workflow_version,
        error: data.error,
        pauseState: data.pause_state || null,
        approval: data.results?.approval || null,
        results: data.results || null,
        running: live,
        _pollRetryCount: 0,
      })
      if (live) {
        get().schedulePoll(id)
      } else {
        const prevRunning = get().running
        set({ running: false, pollTimer: null })
        if (prevRunning && useUiStore.getState().soundEffects) {
          playChime(data.status === 'success' ? 'success' : 'error')
        }
        // The terminal row may have been read before the final commit
        // landed (trace/node_statuses empty for one tick). loadTrace
        // retries exactly like the WS path, then stops.
        get().loadTrace(id, 30, seq)
      }
    } catch (err) {
      if (get().executionId !== id || get()._loadSeq !== seq) return
      const retryCount = (get()._pollRetryCount || 0) + 1
      set({ _pollRetryCount: retryCount })
      if (retryCount > 10) {
        set({ running: false, error: { code: 'POLL_FAILED', message: err.message } })
        return
      }
      get().schedulePoll(id)
    }
  },

  schedulePoll(id) {
    if (get().executionId !== id) return
    const seq = get()._loadSeq
    const { pollTimer } = get()
    if (pollTimer) clearTimeout(pollTimer)
    set({
      pollTimer: setTimeout(() => {
        if (get().executionId === id && get()._loadSeq === seq) get().poll(id, seq)
      }, 500),
    })
  },

  close() {
    // Invalidate any in-flight async connect() (it awaits a WS ticket).
    set({ _connectSeq: (get()._connectSeq || 0) + 1 })
    const { socket, pollTimer } = get()
    if (socket) {
      socket.onmessage = null
      socket.onerror = null
      socket.onclose = null
      try {
        socket.close()
      } catch {
        /* noop */
      }
      set({ socket: null })
    }
    if (pollTimer) clearTimeout(pollTimer)
    const batchHandle = get().rafBatchHandle
    if (batchHandle && typeof cancelAnimationFrame === 'function') {
      cancelAnimationFrame(batchHandle)
    }
    set({ pollTimer: null, rafBatchHandle: null, pendingNodeUpdates: {} })
  },
}))

if (typeof window !== 'undefined' && import.meta.env?.DEV) window.__executionStore = useExecutionStore