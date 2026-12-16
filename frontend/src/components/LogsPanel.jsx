// LogsPanel: docked bottom execution logs panel
// Displays live execution logs, node status, duration, item counts,
// Input/Output data inspection with Schema / Table / JSON segmented views,
// syncs selection with the canvas on click, and can pop out into the full console.

import { Fragment, memo, useState, useRef, useEffect, useMemo, useCallback } from 'react'
import { api } from '../api'
import { useExecutionStore } from '../stores/executionStore'
import { useWorkflowStore } from '../stores/workflowStore'
import { useUiStore } from '../stores/uiStore'
import { NodeIcon } from './NodeIcons'
import LiveStepStream from './LiveStepStream'
import { TableView, SchemaView } from './DataViewer'
import JsonTree from './JsonTree'
import NodeOutputDataModal from './NodeOutputDataModal'
import { findPreviewTruncation, stripPreviewMarkers } from '../utils/preview'
import {
  extractTraceRecords,
  formatRecordPreview,
  matchesQuery,
  recordMatchesQuery,
  traceStepHaystack,
  unrollItems,
} from '../utils/logRecords'

function fmtTime(iso) {
  if (!iso) return ''
  try {
    const d = new Date(iso)
    return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
  } catch {
    return ''
  }
}

function fmtDuration(ms) {
  if (ms == null) return ''
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

const MAX_VISIBLE_LOG_ROWS = 100

function LogsPanel({ onOpenConsole, onOpenDebugger }) {
  const handleOpenConsole = onOpenConsole || onOpenDebugger
  const [open, setOpen] = useState(() => {
    try {
      return localStorage.getItem('workflow_logs_open') === 'true'
    } catch {
      return false
    }
  })

  const [panelHeight, setPanelHeight] = useState(() => {
    try {
      const saved = Number(localStorage.getItem('workflow_logs_height_foundry'))
      return saved && saved >= 200 && saved <= 700 ? saved : 320
    } catch {
      return 320
    }
  })

  const [isResizing, setIsResizing] = useState(false)

  const [syncWithCanvas, setSyncWithCanvas] = useState(() => {
    try {
      const v = localStorage.getItem('workflow_logs_sync')
      return v === null ? true : v === 'true'
    } catch {
      return true
    }
  })

  // 'logs' | 'input' | 'output'
  const [activeTab, setActiveTab] = useState('logs')

  // 'schema' | 'table' | 'json'
  const [viewMode, setViewMode] = useState(() => {
    try {
      return localStorage.getItem('workflow_logs_view_mode_foundry') || 'json'
    } catch {
      return 'json'
    }
  })

  const [search, setSearch] = useState('')
  const [searchOpen, setSearchOpen] = useState(false)
  const [expandedRecordSteps, setExpandedRecordSteps] = useState(() => new Set())
  const [visibleLogLimit, setVisibleLogLimit] = useState(MAX_VISIBLE_LOG_ROWS)
  const [menuOpen, setMenuOpen] = useState(false)
  const menuRef = useRef(null)
  const logListRef = useRef(null)

  const trace = useExecutionStore((s) => s.trace)
  const executionId = useExecutionStore((s) => s.executionId)
  const ensureTrace = useExecutionStore((s) => s.ensureTrace)
  const executionStatus = useExecutionStore((s) => s.status)
  const running = useExecutionStore((s) => s.running)
  const executionError = useExecutionStore((s) => s.error)
  const clearExecution = useExecutionStore((s) => s.clear)
  const results = useExecutionStore((s) => s.results)
  const [hydrated, setHydrated] = useState(null)
  const [loadingFullData, setLoadingFullData] = useState(false)
  const [fullDataError, setFullDataError] = useState(null)
  const [outputModalOpen, setOutputModalOpen] = useState(false)
  const loadRequestRef = useRef(0)
  const autoLoadKeyRef = useRef(null)

  const nodes = useWorkflowStore((s) => s.nodes)
  const selectNode = useUiStore((s) => s.selectNode)
  const selectedNodeId = useUiStore((s) => s.selectedNodeId)

  // Map node_id -> canvas node object
  const nodeMap = useMemo(() => {
    const m = new Map()
    for (const n of nodes) {
      m.set(n.id, n.data?.node || n)
    }
    return m
  }, [nodes])

  // The workflow editor hydrates executions from the compact summary. Pull
  // the preview trace only once the logs dock is actually visible.
  useEffect(() => {
    if (open && executionId && ensureTrace) ensureTrace()
  }, [open, executionId, ensureTrace])

  function toggleOpen() {
    setOpen((prev) => {
      const next = !prev
      try {
        localStorage.setItem('workflow_logs_open', String(next))
      } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
      return next
    })
  }

  function handleTabClick(tab) {
    if (!open) {
      // If collapsed, clicking any tab automatically expands the panel and switches to that tab
      setOpen(true)
      try {
        localStorage.setItem('workflow_logs_open', 'true')
      } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
      setActiveTab(tab)
    } else if (activeTab === tab) {
      // If already open on this tab, clicking toggles it closed
      setOpen(false)
      try {
        localStorage.setItem('workflow_logs_open', 'false')
      } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
    } else {
      // If open on a different tab, immediately switch to the target tab
      setActiveTab(tab)
    }
  }

  function toggleSync() {
    setSyncWithCanvas((prev) => {
      const next = !prev
      try {
        localStorage.setItem('workflow_logs_sync', String(next))
      } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
      return next
    })
    setMenuOpen(false)
  }

  function handleSelectViewMode(mode) {
    setViewMode(mode)
    try {
      localStorage.setItem('workflow_logs_view_mode_foundry', mode)
    } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
  }

  // Close menu on click outside
  useEffect(() => {
    if (!menuOpen) return
    function handleClick(e) {
      if (menuRef.current && !menuRef.current.contains(e.target)) {
        setMenuOpen(false)
      }
    }
    function handleKey(e) {
      if (e.key === 'Escape') setMenuOpen(false)
    }
    window.addEventListener('pointerdown', handleClick, true)
    window.addEventListener('keydown', handleKey, true)
    return () => {
      window.removeEventListener('pointerdown', handleClick, true)
      window.removeEventListener('keydown', handleKey, true)
    }
  }, [menuOpen])

  // Auto-scroll to bottom of logs when running
  useEffect(() => {
    if (open && activeTab === 'logs' && logListRef.current && running) {
      logListRef.current.scrollTop = logListRef.current.scrollHeight
    }
  }, [open, activeTab, trace, running])

  function handleRowClick(step) {
    if (syncWithCanvas && step.node_id) {
      selectNode(step.node_id)
    }
  }

  function handleRowDoubleClick(step) {
    if (step.node_id) {
      selectNode(step.node_id)
      setActiveTab('output')
    }
  }

  function startResize(e) {
    e.preventDefault()
    e.stopPropagation()
    setIsResizing(true)
    const startY = e.clientY
    const startH = panelHeight

    function onPointerMove(ev) {
      const delta = startY - ev.clientY
      const nextH = Math.max(120, Math.min(window.innerHeight * 0.75, startH + delta))
      setPanelHeight(nextH)
    }

    function onPointerUp(ev) {
      setIsResizing(false)
      window.removeEventListener('pointermove', onPointerMove)
      window.removeEventListener('pointerup', onPointerUp)
      const delta = startY - ev.clientY
      const finalH = Math.max(120, Math.min(window.innerHeight * 0.75, startH + delta))
      try {
        localStorage.setItem('workflow_logs_height_foundry', String(Math.round(finalH)))
      } catch (err) { console.error('[flowsmith] components/LogsPanel.jsx', err) }
    }

    window.addEventListener('pointermove', onPointerMove)
    window.addEventListener('pointerup', onPointerUp)
  }

  const hasLogs = Array.isArray(trace) && trace.length > 0

  // Log search covers node names, messages, errors and the per-record
  // input/output payloads. Records inside a connector search/list response
  // are also matched individually and rendered as searchable child rows.
  const logRows = useMemo(() => {
    // Only the Logs tab needs the row/record model. While the dock is closed
    // or showing Steps/Input/Output, avoid scanning hundreds of trace steps.
    if (!open || activeTab !== 'logs') return []
    const q = search.trim()
    return trace.map((step, index) => {
      const node = nodeMap.get(step.node_id) || {}
      const nodeName = node.name || node.display_name || step.node_id || ''
      const allRecords = extractTraceRecords(step)
      const matchingRecords = q
        ? allRecords.filter((record) => recordMatchesQuery(record, q))
        : allRecords
      const stepMatches = q ? matchesQuery(traceStepHaystack(step, nodeName), q) : true
      return {
        step,
        index,
        nodeName,
        allRecords,
        records: matchingRecords,
        stepMatches,
        visible: stepMatches || (Boolean(q) && matchingRecords.length > 0),
      }
    })
  }, [open, activeTab, trace, nodeMap, search])

  const visibleLogRows = useMemo(
    () => logRows.filter((row) => row.visible).slice(0, visibleLogLimit),
    [logRows, visibleLogLimit],
  )
  const matchingLogCount = useMemo(
    () => logRows.filter((row) => row.visible).length,
    [logRows],
  )
  const recordRowCount = useMemo(() => {
    const q = search.trim()
    return logRows.reduce(
      (total, row) => total + (q ? row.records.length : row.allRecords.length),
      0,
    )
  }, [logRows, search])

  useEffect(() => {
    setVisibleLogLimit(MAX_VISIBLE_LOG_ROWS)
  }, [search])

  function toggleRecordStep(key) {
    setExpandedRecordSteps((prev) => {
      const next = new Set(prev)
      if (next.has(key)) next.delete(key)
      else next.add(key)
      return next
    })
  }

  function showMoreLogs() {
    setVisibleLogLimit((limit) => limit + MAX_VISIBLE_LOG_ROWS)
  }

  // Active step for Input/Output inspection
  const activeStep = useMemo(() => {
    if (selectedNodeId) {
      const found = trace.find((s) => s.node_id === selectedNodeId)
      if (found) return found
    }
    return trace.length > 0 ? trace[trace.length - 1] : null
  }, [trace, selectedNodeId])

  // Active data for Input or Output. The execution payload is a bounded
  // preview; hydrate the selected node's complete stored output just like
  // the node editor and execution-detail views.
  const sourceRaw = useMemo(() => {
    if (!activeStep || (activeTab !== 'input' && activeTab !== 'output')) return null
    return activeTab === 'input'
      ? (activeStep.full_inputs ?? results?.inputs?.[activeStep.node_id] ?? activeStep.inputs)
      : (activeStep.full_outputs ?? results?.outputs?.[activeStep.node_id] ?? activeStep.outputs)
  }, [activeStep, activeTab, results])
  const preview = useMemo(() => findPreviewTruncation(sourceRaw), [sourceRaw])
  const hydratedRaw =
    hydrated
    && hydrated.executionId === executionId
    && hydrated.nodeId === activeStep?.node_id
      ? hydrated.data
      : null

  useEffect(() => {
    loadRequestRef.current += 1
    setHydrated(null)
    setLoadingFullData(false)
    setFullDataError(null)
    setOutputModalOpen(false)
    autoLoadKeyRef.current = null
  }, [executionId, activeStep?.node_id, activeTab])

  useEffect(() => {
    setFullDataError(null)
  }, [sourceRaw])

  const loadFullData = useCallback(async () => {
    if (!executionId || !activeStep?.node_id || activeTab !== 'output' || loadingFullData) return
    const requestId = ++loadRequestRef.current
    setLoadingFullData(true)
    setFullDataError(null)
    try {
      const result = await api.getExecutionNodeOutput(executionId, activeStep.node_id)
      if (requestId !== loadRequestRef.current) return
      const full = result?.output ?? result
      if (full != null) {
        setHydrated({
          executionId,
          nodeId: activeStep.node_id,
          data: full,
        })
      }
    } catch (err) {
      if (requestId !== loadRequestRef.current) return
      setFullDataError(err?.message || 'Could not load the complete output.')
    } finally {
      if (requestId === loadRequestRef.current) setLoadingFullData(false)
    }
  }, [activeStep?.node_id, activeTab, executionId, loadingFullData])

  useEffect(() => {
    if (!preview || hydratedRaw != null || activeTab !== 'output' || !executionId) return
    if (preview.total > 100) return
    const key = `${executionId}:${activeStep?.node_id}:${preview.total}:${preview.returned}`
    if (autoLoadKeyRef.current === key) return
    autoLoadKeyRef.current = key
    loadFullData()
  }, [activeStep?.node_id, activeTab, executionId, hydratedRaw, loadFullData, preview])

  const stepData = useMemo(() => {
    const raw = hydratedRaw ?? (preview ? stripPreviewMarkers(sourceRaw) : sourceRaw)
    const items = unrollItems(raw)
    return { raw, items }
  }, [hydratedRaw, preview, sourceRaw])

  // Filter items by search query
  const displayItems = useMemo(() => {
    if (!search.trim()) return stepData.items
    const q = search.trim().toLowerCase()
    return stepData.items.filter((item) => {
      try {
        return JSON.stringify(item).toLowerCase().includes(q)
      } catch {
        return false
      }
    })
  }, [stepData.items, search])

  const activeNode = activeStep ? nodeMap.get(activeStep.node_id) || {} : {}
  const activeNodeName = activeNode.name || activeNode.display_name || activeStep?.node_id || 'Node'

  return (
    <div
      className={`logs-dock ${open ? 'expanded' : 'collapsed'} ${isResizing ? 'resizing' : ''}`}
      style={open ? { height: `${panelHeight}px` } : undefined}
    >
      {/* Top resize handle when expanded */}
      {open && (
        <div
          className="logs-resizer"
          onPointerDown={startResize}
          title="Drag to resize logs panel"
        />
      )}

      {/* Dock Bar / Header */}
      <div className="logs-header" onClick={toggleOpen}>
        <div className="logs-header-left" onClick={(e) => e.stopPropagation()}>
          {/* Main Logs View Button */}
          <button
            type="button"
            className={`logs-tab-btn ${open && activeTab === 'logs' ? 'active' : ''}`}
            onClick={(e) => {
              e.stopPropagation()
              handleTabClick('logs')
            }}
            title="All execution logs"
          >
            <span className="logs-icon">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="16" y1="13" x2="8" y2="13" />
                <line x1="16" y1="17" x2="8" y2="17" />
              </svg>
            </span>
            <span className="logs-title">Logs</span>
            {hasLogs && <span className="logs-count-chip">{trace.length}</span>}
          </button>

          {/* Live sequential steps with inline input/output */}
          <button
            type="button"
            className={`logs-tab-btn steps ${open && activeTab === 'steps' ? 'active' : ''}`}
            onClick={(e) => {
              e.stopPropagation()
              handleTabClick('steps')
            }}
            title="Live step-by-step execution with inputs, outputs and metadata"
          >
            <span className="logs-title">Steps</span>
            {hasLogs && <span className="logs-count-chip">{trace.length}</span>}
          </button>

          {/* Input Tab */}
          <button
            type="button"
            className={`logs-tab-btn input ${open && activeTab === 'input' ? 'active' : ''}`}
            onClick={(e) => {
              e.stopPropagation()
              handleTabClick('input')
            }}
            title="Trace Input data for the active node"
          >
            Input
          </button>

          {/* Output Tab */}
          <button
            type="button"
            className={`logs-tab-btn output ${open && activeTab === 'output' ? 'active' : ''}`}
            onClick={(e) => {
              e.stopPropagation()
              handleTabClick('output')
            }}
            title="Trace Output data for the active node"
          >
            Output
          </button>

          {/* Step Selector dropdown when looking at Input or Output */}
          {hasLogs && (activeTab === 'input' || activeTab === 'output') && (
            <div className="logs-step-picker">
              <select
                className="logs-step-select"
                value={activeStep?.node_id || ''}
                onChange={(e) => selectNode(e.target.value)}
                title="Select node to trace"
              >
                {trace.map((s, idx) => {
                  const n = nodeMap.get(s.node_id) || {}
                  const dName = n.name || n.display_name || s.node_id
                  return (
                    <option key={s.node_id || idx} value={s.node_id}>
                      {dName}
                    </option>
                  )
                })}
              </select>
            </div>
          )}

          {running && (
            <span className="logs-status-pill running">
              <span className="pulse-dot" />
              Executing...
            </span>
          )}

          {!running && executionStatus && activeTab === 'logs' && (
            <span className={`logs-status-pill ${executionStatus}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              {executionStatus === 'success' ? (
                <>
                  <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>
                  <span>Finished</span>
                </>
              ) : executionStatus === 'failed' || executionStatus === 'error' ? (
                <>
                  <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                  <span>Failed</span>
                </>
              ) : (
                <span>{executionStatus}</span>
              )}
            </span>
          )}
        </div>

        <div className="logs-header-right" onClick={(e) => e.stopPropagation()}>
          {open && hasLogs && activeTab === 'logs' && (
            <button
              type="button"
              className="ghost small logs-tool-btn"
              onClick={clearExecution}
              title="Clear execution logs"
            >
              Clear
            </button>
          )}

          {open && (
            <div ref={menuRef} style={{ position: 'relative' }}>
              <button
                type="button"
                className="ghost small logs-tool-btn"
                onClick={() => setMenuOpen((v) => !v)}
                title="Options"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="currentColor">
                  <circle cx="12" cy="12" r="2" />
                  <circle cx="19" cy="12" r="2" />
                  <circle cx="5" cy="12" r="2" />
                </svg>
              </button>

              {menuOpen && (
                <div className="logs-options-menu">
                  <button
                    type="button"
                    className="logs-menu-item"
                    onClick={toggleSync}
                  >
                    <span className="logs-check">
                      {syncWithCanvas ? (
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>
                      ) : null}
                    </span>
                    <span>Sync selection with canvas</span>
                  </button>
                  <button
                    type="button"
                    className="logs-menu-item"
                    onClick={() => {
                      setMenuOpen(false)
                      handleOpenConsole?.()
                    }}
                  >
                    <span className="logs-check" />
                    <span>Open in Console</span>
                  </button>
                </div>
              )}
            </div>
          )}

          {!open && (
            <span className="logs-mini-right-icon" title="Logs panel">
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z" />
                <polyline points="14 2 14 8 20 8" />
                <line x1="16" y1="13" x2="8" y2="13" />
                <line x1="16" y1="17" x2="8" y2="17" />
              </svg>
            </span>
          )}

          <button
            type="button"
            className="ghost small logs-toggle-btn"
            onClick={toggleOpen}
            title={open ? 'Collapse logs' : 'Expand logs'}
          >
            <svg
              width="14"
              height="14"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2.2"
              strokeLinecap="round"
              strokeLinejoin="round"
              style={{ transform: open ? 'rotate(180deg)' : 'rotate(0deg)', transition: 'transform 0.15s ease' }}
            >
              <polyline points="18 15 12 9 6 15" />
            </svg>
          </button>
        </div>
      </div>

      {/* Sub-toolbar row for the log stream: record/node search + counts */}
      {open && (activeTab === 'logs' || activeTab === 'steps') && (hasLogs || running) && (
        <div className="logs-sub-toolbar logs-sub-toolbar--logs">
          <div className="logs-sub-left">
            <div className="logs-search-wrap">
              <button
                type="button"
                className={`logs-search-toggle ${searchOpen || search ? 'active' : ''}`}
                onClick={() => setSearchOpen((v) => !v)}
                title="Search logs, nodes, records and errors"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="11" cy="11" r="8" />
                  <line x1="21" y1="21" x2="16.65" y2="16.65" />
                </svg>
              </button>
              {(searchOpen || search) && (
                <input
                  type="text"
                  className="logs-search-input"
                  placeholder="Search logs, nodes or records…"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  autoFocus
                  aria-label="Search execution logs"
                />
              )}
            </div>
            <span className="logs-item-count" data-testid="logs-search-count">
              {activeTab === 'steps'
                ? `${trace.length} ${trace.length === 1 ? 'step' : 'steps'}`
                : search.trim()
                  ? `${matchingLogCount} of ${logRows.length} steps`
                  : `${logRows.length} ${logRows.length === 1 ? 'step' : 'steps'}`}
              {activeTab === 'logs' && recordRowCount > 0 ? ` · ${recordRowCount} ${recordRowCount === 1 ? 'record' : 'records'}` : ''}
            </span>
          </div>
        </div>
      )}

      {/* Sub-toolbar row for Input / Output mode (matches screenshot) */}
      {open && (activeTab === 'input' || activeTab === 'output') && (
        <div className="logs-sub-toolbar">
          <div className="logs-sub-left">
            {/* Search Icon / Toggle */}
            <div className="logs-search-wrap">
              <button
                type="button"
                className={`logs-search-toggle ${searchOpen || search ? 'active' : ''}`}
                onClick={() => setSearchOpen((v) => !v)}
                title="Search properties & values"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="11" cy="11" r="8" />
                  <line x1="21" y1="21" x2="16.65" y2="16.65" />
                </svg>
              </button>
              {(searchOpen || search) && (
                <input
                  type="text"
                  className="logs-search-input"
                  placeholder="Filter keys or values…"
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                  autoFocus
                />
              )}
            </div>

            {/* Segmented control: [ Schema | Table | JSON ] (exact match to screenshot) */}
            <div className="logs-segmented-group" role="group" aria-label="View mode">
              <button
                type="button"
                className={`logs-segmented-btn ${viewMode === 'schema' ? 'active' : ''}`}
                onClick={() => handleSelectViewMode('schema')}
                title="Schema / Tree view"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="4" width="7" height="4" rx="1.5" />
                  <rect x="9" y="10" width="7" height="4" rx="1.5" />
                  <rect x="9" y="16" width="7" height="4" rx="1.5" />
                  <path d="M3 6v12h6" />
                  <line x1="3" y1="12" x2="9" y2="12" />
                </svg>
                <span className="logs-segmented-label">Schema</span>
              </button>
              <button
                type="button"
                className={`logs-segmented-btn ${viewMode === 'table' ? 'active' : ''}`}
                onClick={() => handleSelectViewMode('table')}
                title="Table view"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
                  <rect x="3" y="3" width="18" height="18" rx="2" />
                  <line x1="3" y1="9" x2="21" y2="9" />
                  <line x1="3" y1="15" x2="21" y2="15" />
                  <line x1="9" y1="3" x2="9" y2="21" />
                  <line x1="15" y1="3" x2="15" y2="21" />
                </svg>
                <span className="logs-segmented-label">Table</span>
              </button>
              <button
                type="button"
                className={`logs-segmented-btn ${viewMode === 'json' ? 'active' : ''}`}
                onClick={() => handleSelectViewMode('json')}
                title="JSON view"
              >
                <span className="logs-json-glyph">{'{ }'}</span>
                <span className="logs-segmented-label">JSON</span>
              </button>
            </div>

            {/* Item count text (exact match to screenshot) */}
            <span className="logs-item-count">
              {stepData.items.length} {stepData.items.length === 1 ? 'item' : 'items'}
            </span>
          </div>

          <div className="logs-sub-right">
            {activeStep && (
              <span className="logs-sub-node-badge">
                <NodeIcon type={activeNode.type} icon={activeNode.icon} size={16} />
                <span>{activeNodeName}</span>
              </span>
            )}
          </div>
        </div>
      )}

      {/* Expanded Logs Body */}
      {open && (
        <div className="logs-body">
          {activeTab === 'steps' ? (
            /* Live sequential steps: input/output/metadata inline */
            <LiveStepStream
              steps={trace}
              nodeMap={nodeMap}
              search={search}
              running={running}
            />
          ) : activeTab === 'logs' ? (
            /* Execution logs list */
            !hasLogs && !running ? (
              <div className="logs-empty-state">
                <span>Nothing to display yet. Execute the workflow to see execution logs.</span>
              </div>
            ) : (
              <div ref={logListRef} className="logs-stream">
                {visibleLogRows.map(({ step, index, nodeName, records, allRecords }) => {
                  const node = nodeMap.get(step.node_id) || {}
                  const displayName = nodeName || node.name || node.display_name || step.node_id
                  const isSelected = selectedNodeId === step.node_id
                  const status = step.status || 'running'
                  const rowKey = step.id || `${step.node_id}_${index}`
                  const hasRecordChildren = allRecords.length > 1
                  const recordSearchActive = Boolean(search.trim())
                  const recordsExpanded = recordSearchActive || expandedRecordSteps.has(rowKey)
                  const shownRecords = recordsExpanded ? records.slice(0, 200) : []
                  const outputPayload = step.full_outputs ?? step.outputs
                  const outputItems = Array.isArray(outputPayload)
                    ? outputPayload
                    : Array.isArray(outputPayload?.main)
                      ? outputPayload.main
                      : null
                  const itemLabel = step.item_index != null && step.item_total != null
                    ? `Record ${step.item_index}/${step.item_total}`
                    : outputItems
                      ? `${outputItems.length} items`
                      : (step.output_count != null ? `${step.output_count} items` : '')

                  return (
                    <Fragment key={rowKey}>
                      <div
                        className={`logs-row ${status} ${isSelected ? 'selected' : ''}`}
                        onClick={() => handleRowClick(step)}
                        onDoubleClick={() => handleRowDoubleClick(step)}
                        title="Click to select on canvas, double-click to view output"
                      >
                        <span className="logs-col-time">{fmtTime(step.started_at)}</span>

                        <span className={`logs-col-status status-${status}`} style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                          {status === 'success' && (
                            <>
                              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><polyline points="20 6 9 17 4 12"/></svg>
                              <span>Success</span>
                            </>
                          )}
                          {status === 'running' && (
                            <>
                              <span className="status-dot-pulse" style={{ display: 'inline-block', width: 6, height: 6, borderRadius: '50%', background: 'currentColor' }} />
                              <span>Running</span>
                            </>
                          )}
                          {(status === 'failed' || status === 'error') && (
                            <>
                              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                              <span>Error</span>
                            </>
                          )}
                          {status === 'skipped' && <span>— Skipped</span>}
                          {status === 'waiting_approval' && (
                            <>
                              <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect width="4" height="16" x="6" y="4"/><rect width="4" height="16" x="14" y="4"/></svg>
                              <span>Waiting</span>
                            </>
                          )}
                        </span>

                        <span className="logs-col-node">
                          <NodeIcon type={node.type} icon={node.icon} size={16} />
                          <span className="logs-node-name">{displayName}</span>
                          {step.item_index != null && (
                            <span className="logs-record-chip">#{step.item_index}</span>
                          )}
                        </span>

                        <span className="logs-col-duration">{fmtDuration(step.duration_ms)}</span>

                        <span className="logs-col-items">{itemLabel}</span>

                        <span className="logs-col-msg">
                          {step.error ? (
                            <span className="logs-error-text">
                              {typeof step.error === 'string' ? step.error : (step.error.message || JSON.stringify(step.error))}
                            </span>
                          ) : (
                            step.note || (status === 'success' ? 'Finished successfully' : '')
                          )}
                        </span>
                      </div>

                      {hasRecordChildren && !recordSearchActive && (
                        <button
                          type="button"
                          className="logs-record-toggle"
                          onClick={(e) => {
                            e.stopPropagation()
                            toggleRecordStep(rowKey)
                          }}
                        >
                          {recordsExpanded ? '▾ Hide' : '▸ Show'} {allRecords.length} records
                        </button>
                      )}

                      {shownRecords.map((record, recordIndex) => (
                        <div
                          key={`${rowKey}_record_${recordIndex}`}
                          className="logs-row logs-record-row"
                          onClick={() => handleRowClick(step)}
                          onDoubleClick={() => handleRowDoubleClick(step)}
                          title="Record carried by this step. Double-click to open the full output."
                        >
                          <span className="logs-col-time" />
                          <span className="logs-col-status status-success">
                            <span className="logs-record-dot" />
                            <span>Record</span>
                          </span>
                          <span className="logs-col-node">
                            <span className="logs-record-index">#{recordIndex + 1}</span>
                            <span className="logs-node-name">{displayName}</span>
                          </span>
                          <span className="logs-col-duration" />
                          <span className="logs-col-items">{step.item_total ? `${step.item_total} total` : ''}</span>
                          <span className="logs-col-msg" title={formatRecordPreview(record, 500)}>
                            {formatRecordPreview(record)}
                          </span>
                        </div>
                      ))}

                      {recordsExpanded && records.length > shownRecords.length && (
                        <div className="logs-record-more">
                          Showing {shownRecords.length} of {records.length} matching records. Double-click the step to inspect the full output.
                        </div>
                      )}
                    </Fragment>
                  )
                })}

                {matchingLogCount > visibleLogRows.length && (
                  <button type="button" className="logs-show-more" onClick={showMoreLogs}>
                    Show more log rows ({visibleLogRows.length} of {matchingLogCount})
                  </button>
                )}

                {executionError && (
                  <div className="logs-row error execution-fatal">
                    <span className="logs-col-time" />
                    <span className="logs-col-status status-error" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                      <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
                      <span>Run Error</span>
                    </span>
                    <span className="logs-col-node" />
                    <span className="logs-col-duration" />
                    <span className="logs-col-items" />
                    <span className="logs-col-msg logs-error-text">
                      {typeof executionError === 'string' ? executionError : (executionError.message || JSON.stringify(executionError))}
                    </span>
                  </div>
                )}
              </div>
            )
          ) : (
            /* Input or Output Data Inspector */
            <div className="logs-data-body">
              {preview && hydratedRaw == null && (
                <div
                  className="banner-inline info"
                  role="status"
                  style={{ marginBottom: 8, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}
                >
                  <span>
                    {loadingFullData
                      ? `Loading all ${preview.total.toLocaleString()} records…`
                      : `Preview: showing ${preview.returned.toLocaleString()} of ${preview.total.toLocaleString()} records.`}
                  </span>
                  {activeTab === 'output' && !loadingFullData && preview.total <= 100 && (
                    <button
                      type="button"
                      className="ghost small"
                      onClick={loadFullData}
                      style={{ flexShrink: 0 }}
                    >
                      Load all {preview.total.toLocaleString()}
                    </button>
                  )}
                  {activeTab === 'output' && preview.total > 100 && executionId && activeStep?.node_id && (
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => setOutputModalOpen(true)}
                      style={{ flexShrink: 0 }}
                    >
                      Browse data ({preview.total.toLocaleString()})
                    </button>
                  )}
                  {fullDataError && (
                    <span style={{ color: '#fca5a5', fontSize: 11 }}>{fullDataError}</span>
                  )}
                </div>
              )}
              {stepData.items.length === 0 && !running ? (
                <div className="logs-empty-state">
                  <span>No {activeTab} data for this step yet. Execute the workflow to trace data.</span>
                </div>
              ) : (
                <>
                  {viewMode === 'table' && <TableView data={displayItems} />}
                  {viewMode === 'schema' && <SchemaView data={displayItems} />}
                  {viewMode === 'json' && (
                    <div className="logs-json-wrap">
                      <JsonTree
                        value={search ? displayItems : (stepData.raw || stepData.items)}
                        search={search}
                      />
                    </div>
                  )}
                </>
              )}
            </div>
          )}
        </div>
      )}
      <NodeOutputDataModal
        open={outputModalOpen}
        onClose={() => setOutputModalOpen(false)}
        executionId={executionId}
        nodeId={activeStep?.node_id}
        nodeLabel={activeNodeName}
      />
    </div>
  )
}

export default memo(LogsPanel)
