import React, { Component, useEffect, useRef, useState, isValidElement } from 'react'
import { useParams, useNavigate } from 'react-router-dom'
import { ReactFlowProvider } from '@xyflow/react'
import TopBar from '../components/TopBar'
import Sidebar from '../components/Sidebar'
import Canvas from '../components/Canvas'
import ExecutionInspector from '../components/ExecutionInspector'
import { useWorkflowStore, isDirty, confirmDiscard } from '../stores/workflowStore'
import { useUiStore } from '../stores/uiStore'
import { useExecutionStore } from '../stores/executionStore'
import PageHeader from '../components/shared/PageHeader'
import LogsPanel from '../components/LogsPanel'
import WorkflowHistoryDrawer from '../components/WorkflowHistoryDrawer'
import SmithDrawer from '../components/SmithDrawer'
import WorkflowTestsModal from '../components/WorkflowTestsModal'
import StepDataModal from '../components/StepDataModal'
import { useStepDataStore } from '../stores/stepDataStore'
import { api, setToken } from '../api'

class CanvasErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }
  static getDerivedStateFromError(error) {
    return { error }
  }
  componentDidCatch(error, info) {
    console.error('Canvas render error contained:', error, info)
  }
  render() {
    if (this.state.error) {
      return (
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: '2rem', textAlign: 'center', background: 'var(--bg, #0b0e14)', color: 'var(--text, #f8fafc)' }}>
          <div style={{ width: 48, height: 48, borderRadius: '50%', background: 'rgba(239, 68, 68, 0.15)', color: '#ef4444', display: 'flex', alignItems: 'center', justifyContent: 'center', marginBottom: 16 }}>
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
              <line x1="12" y1="9" x2="12" y2="13" />
              <line x1="12" y1="17" x2="12.01" y2="17" />
            </svg>
          </div>
          <h3 style={{ margin: '0 0 8px', fontSize: 18, fontWeight: 600 }}>Canvas Render Interrupted</h3>
          <p style={{ margin: '0 0 16px', color: 'var(--muted, #8492a6)', maxWidth: 460, fontSize: 13, lineHeight: 1.5 }}>
            A node or edge failed to render properly. Your workflow data is safe.
          </p>
          <div style={{ padding: '8px 14px', borderRadius: 6, background: 'rgba(239, 68, 68, 0.08)', border: '1px solid rgba(239, 68, 68, 0.25)', color: '#fca5a5', fontFamily: 'monospace', fontSize: 12, marginBottom: 16, maxWidth: 500, overflowX: 'auto' }}>
            {this.state.error?.message || String(this.state.error)}
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="primary" onClick={() => this.setState({ error: null })}>
              Retry Canvas
            </button>
            <button type="button" className="ghost" onClick={() => window.location.reload()}>
              Reload Editor
            </button>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

export default function WorkflowEditorPage() {
  const { id } = useParams()
  const navigate = useNavigate()
  const workflow = useWorkflowStore(s => s.workflow)
  const hydratedId = useWorkflowStore(s => s.hydratedId)
  const loading = useWorkflowStore(s => s.loading)
  const error = useWorkflowStore(s => s.error)
  const executionError = useExecutionStore(s => s.error)
  const executionStatus = useExecutionStore(s => s.status)
  const loadStepAvailability = useStepDataStore(s => s.loadAvailability)
  const activeError = error || executionError
  const load = useWorkflowStore(s => s.load)
  const sidebarOpen = useUiStore(s => s.sidebarOpen)
  const toggleSidebar = useUiStore(s => s.toggleSidebar)
  const closeSidebar = useUiStore(s => s.closeSidebar)
  const historyDrawerOpen = useUiStore(s => s.historyDrawerOpen)
  const closeHistoryDrawer = useUiStore(s => s.closeHistoryDrawer)
  const hasExecution = useExecutionStore(s => !!s.executionId)
  const [localError, setLocalError] = useState(null)
  const [debuggerOpen, setDebuggerOpen] = useState(false)
  const [smithOpen, setSmithOpen] = useState(false)
  const [testsOpen, setTestsOpen] = useState(false)
  const [collaborators, setCollaborators] = useState([])
  // Set when the user cancels the discard prompt. Navigate back to the
  // current workflow without re-fetching it, otherwise the reload would
  // overwrite the edits the user just chose to keep.
  const skipReloadRef = useRef(false)

  const handleSetDebuggerOpen = (val) => {
    setDebuggerOpen((prev) => {
      const next = typeof val === 'function' ? val(prev) : val
      if (next) {
        closeSidebar()
        closeHistoryDrawer()
        setSmithOpen(false)
      }
      return next
    })
  }

  const handleToggleSidebar = () => {
    if (debuggerOpen) setDebuggerOpen(false)
    if (smithOpen) setSmithOpen(false)
    toggleSidebar()
  }

  const leaveEditor = (target) => {
    const dirty = isDirty()
    if (dirty && !confirmDiscard()) return false
    if (dirty) useWorkflowStore.getState().discardUnsavedChanges()
    navigate(target)
    return true
  }

  useEffect(() => {
    if (!id) return
    if (skipReloadRef.current) {
      skipReloadRef.current = false
      return
    }

    let active = true
    // SPA navigation may enter the editor without a shell boot. Ensure the
    // node catalog is available; init is idempotent when already loaded.
    useWorkflowStore.getState().init(id, false).catch(() => {})
    // Guard unsaved changes before touching the current editor's panels or
    // selection. This also covers returning to the same workflow from the
    // list after leaving it dirty: reloading would silently discard edits.
    if (workflow && isDirty()) {
      if (!confirmDiscard()) {
        if (workflow.id !== id) {
          skipReloadRef.current = true
          navigate(`/workflows/${workflow.id}`, { replace: true })
        }
        return
      }
    }

    // Ensure panels from the previous workflow are not left over.
    useUiStore.getState().closeSidebar()
    useUiStore.getState().closeHistoryDrawer()
    useUiStore.getState().closeNodeEditor()
    useUiStore.getState().selectNode(null)
    setDebuggerOpen(false)
    setSmithOpen(false)
    setTestsOpen(false)
    setLocalError(null)
    // Clear any previous execution state immediately on workflow navigation
    useExecutionStore.getState().clear()

    load(id).then(async (loaded) => {
      if (!active || !loaded || loaded.id !== id) return
      // When opening a workflow, attach to live execution or display latest execution status/errors
      try {
        const { api } = await import('../api')
        const { data } = await api.listExecutions({ workflowId: id, pageSize: 5 })
        if (!active) return
        if (Array.isArray(data) && data.length > 0) {
          const activeExecution = data.find(
            (e) =>
              (e.workflow_id === id || !e.workflow_id) &&
              (e.status === 'running' ||
               e.status === 'queued' ||
               e.status === 'waiting' ||
               e.status === 'waiting_approval')
          )
          const target = activeExecution || data[0]
          if (target?.id && active) {
            // Hydrate the canvas from the compact summary; trace payloads
            // load lazily when the logs dock or debugger is opened.
            await useExecutionStore.getState().load(target.id, {
              workflowId: id,
              summaryOnly: true,
            })
          }
        }
      } catch {
        // non-blocking
      }
    }).catch((e) => {
      if (active) setLocalError(e.message)
    })

    return () => {
      active = false
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  // Live execution monitor: when viewing a workflow on screen,
  // detect if an execution was triggered for this workflow and sync it onto the canvas.
  useEffect(() => {
    if (!id) return
    let active = true

    const syncLiveExecution = async () => {
      if (!active) return
      const cur = useExecutionStore.getState()
      // If already tracking an active live execution via socket or pollTimer, let it stream
      if (cur.running && (cur.socket || cur.pollTimer)) {
        return
      }

      try {
        const { api } = await import('../api')
        const { data } = await api.listExecutions({ workflowId: id, pageSize: 3 })
        if (!active || !Array.isArray(data) || !data.length) return

        const runningExec = data.find(
          (e) =>
            (e.workflow_id === id || !e.workflow_id) &&
            (e.status === 'running' ||
             e.status === 'queued' ||
             e.status === 'waiting' ||
             e.status === 'waiting_approval')
        )

        if (runningExec) {
          // Attach only when it is a genuinely different execution. Reloading
          // the execution we already track can replace a terminal success
          // snapshot with stale queued/running data.
          if (runningExec.id !== cur.executionId) {
            await useExecutionStore.getState().load(runningExec.id, {
              workflowId: id,
              summaryOnly: true,
            })
          }
        } else if (cur.workflowId && cur.workflowId !== id) {
          useExecutionStore.getState().clear()
        }
      } catch {
        // non-blocking
      }
    }

    const isActiveWorkflow = Boolean(workflow?.active)
    const onFocusOrShow = () => {
      if (typeof document !== 'undefined' && document.hidden) return
      syncLiveExecution()
    }
    window.addEventListener('focus', onFocusOrShow)
    document.addEventListener('visibilitychange', onFocusOrShow)

    // Only poll periodically in background when webhooks/schedules can trigger runs remotely;
    // manual executions already attach immediately via useExecutionStore.run().
    const timer = isActiveWorkflow
      ? setInterval(() => {
          if (typeof document !== 'undefined' && document.hidden) return
          syncLiveExecution()
        }, 10000)
      : null

    return () => {
      active = false
      window.removeEventListener('focus', onFocusOrShow)
      document.removeEventListener('visibilitychange', onFocusOrShow)
      if (timer) clearInterval(timer)
    }
  }, [id, workflow?.active])

  // Ephemeral editor presence. A single-use WS ticket keeps the session JWT
  // out of the URL; reconnects fetch a fresh ticket.
  useEffect(() => {
    if (!workflow?.id) {
      setCollaborators([])
      return undefined
    }
    let cancelled = false
    let socket = null
    let reconnectTimer = null

    const connect = async () => {
      try {
        const ticket = await api.wsTicket()
        if (cancelled || !ticket?.ticket) return
        const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        socket = new WebSocket(
          `${proto}//${window.location.host}/api/ws/workflows/${encodeURIComponent(workflow.id)}/presence?ticket=${encodeURIComponent(ticket.ticket)}`,
        )
        socket.onmessage = (event) => {
          try {
            const message = JSON.parse(event.data)
            if (message?.type === 'presence') setCollaborators(Array.isArray(message.users) ? message.users : [])
          } catch {
            // Ignore malformed presence frames; the editor remains functional.
          }
        }
        socket.onclose = () => {
          if (!cancelled) reconnectTimer = setTimeout(connect, 4000)
        }
        socket.onerror = () => socket?.close()
      } catch {
        if (!cancelled) reconnectTimer = setTimeout(connect, 8000)
      }
    }

    connect()
    return () => {
      cancelled = true
      clearTimeout(reconnectTimer)
      if (socket) {
        socket.onclose = null
        socket.close()
      }
      setCollaborators([])
    }
  }, [workflow?.id])

  // Load which nodes have stored Step Data, and refresh after a run.
  useEffect(() => {
    if (workflow?.id) loadStepAvailability(workflow.id)
  }, [workflow?.id, loadStepAvailability])

  useEffect(() => {
    if (!workflow?.id || !['success', 'failed', 'cancelled'].includes(executionStatus)) return undefined
    loadStepAvailability(workflow.id)
    // Telemetry is finalized just after the terminal status commit.
    const timer = setTimeout(() => loadStepAvailability(workflow.id), 1500)
    return () => clearTimeout(timer)
  }, [executionStatus, workflow?.id, loadStepAvailability])

  // Leave the page: cleanly clear execution state and close editor overlays
  // so navigating away never leaks sockets, poll timers, or a stale node
  // editor from the workflow that was just closed.
  useEffect(() => () => {
    useExecutionStore.getState().clear()
    useUiStore.getState().closeNodeEditor()
    useUiStore.getState().selectNode(null)
  }, [])

  // Also ensure canvas is visible even if store still loading
  const retryLoad = () => {
    setLocalError(null)
    useWorkflowStore.setState({ error: null })
    load(id).catch((e) => setLocalError(e.message))
  }

  if (localError) {
    return (
      <div className="page">
        <PageHeader title="Workflow" description={id} />
        <div className="banner-inline err" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, flexWrap: 'wrap' }}>
          <span style={{ minWidth: 0, overflowWrap: 'anywhere' }}>{localError}</span>
          <span style={{ display: 'flex', gap: 8, flexShrink: 0 }}>
            <button className="ghost small" onClick={retryLoad}>Retry</button>
            <button className="ghost small" onClick={() => navigate('/workflows')}>Back to list</button>
          </span>
        </div>
      </div>
    )
  }
  if (error && !workflow) {
    return (
      <div className="page">
        <div className="banner err">{typeof error === 'object' && error !== null ? (error.message || JSON.stringify(error)) : error}</div>
        <button className="ghost" onClick={retryLoad}>Retry</button>
        <button className="ghost" onClick={() => navigate('/workflows')}>Back to Workflows</button>
      </div>
    )
  }

  // Never render the editor shell with a different/empty canvas while the
  // requested workflow is still hydrating. This is the first-load blank
  // canvas guard: hydration is keyed to the exact workflow id.
  if (hydratedId !== id) {
    return <div className="center-message">{loading ? 'Loading workflow…' : 'Preparing workflow…'}</div>
  }

  return (
    <div className="workflow-editor-page">
      <div className="workflow-editor-shell">
        <TopBar
          collaborators={collaborators}
          onBack={() => {
            leaveEditor('/workflows')
          }}
          onImportWorkflow={(imported) => {
            navigate(`/workflows/${imported.id}`)
          }}
          debuggerOpen={debuggerOpen}
          setDebuggerOpen={handleSetDebuggerOpen}
          hasExecution={hasExecution}
          onLogout={() => { setToken(null); window.location.reload() }}
          onOpenHistory={() => {
            if (debuggerOpen) setDebuggerOpen(false)
            if (smithOpen) setSmithOpen(false)
            closeSidebar()
            useUiStore.getState().toggleHistoryDrawer()
          }}
          onOpenExecutions={() => {
            leaveEditor(id ? `/executions?workflow_id=${id}` : '/executions')
          }}
          onOpenApprovals={() => leaveEditor('/approvals')}
          onOpenTemplates={() => leaveEditor('/templates')}
          onOpenEnv={() => leaveEditor('/variables')}
          onOpenTests={() => {
            if (debuggerOpen) setDebuggerOpen(false)
            if (smithOpen) setSmithOpen(false)
            closeHistoryDrawer()
            setTestsOpen(true)
          }}
          onOpenRag={() => leaveEditor('/knowledge')}
          onOpenSmith={() => {
            if (debuggerOpen) setDebuggerOpen(false)
            closeHistoryDrawer()
            setSmithOpen(true)
          }}
        />
        {activeError && !debuggerOpen && (
          <div
            className="banner-inline err"
            style={{
              margin: '8px 16px 0',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              zIndex: 10,
              boxShadow: '0 2px 12px rgba(0,0,0,0.3)',
            }}
          >
            <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap', marginRight: 12 }}>
              {typeof activeError === 'object' && activeError !== null && !isValidElement(activeError)
                ? (activeError.message || (activeError.code ? `${activeError.code}: ${JSON.stringify(activeError.details || activeError)}` : JSON.stringify(activeError)))
                : String(activeError)}
            </span>
            <button
              className="ghost"
              style={{ padding: '2px 8px', fontSize: 12, flexShrink: 0 }}
              onClick={() => {
                if (error) useWorkflowStore.setState({ error: null })
                if (executionError) useExecutionStore.setState({ error: null })
              }}
            >
              Dismiss
            </button>
          </div>
        )}
        <div className="main" style={{ flex: 1, minHeight: 0, minWidth: 0, overflow: 'hidden', position: 'relative', display: 'flex' }}>
          <ReactFlowProvider>
            <div className="canvas-wrapper">
              <CanvasErrorBoundary>
                <Canvas />
              </CanvasErrorBoundary>
              <LogsPanel onOpenDebugger={() => handleSetDebuggerOpen(true)} />
            </div>
            <WorkflowHistoryDrawer />
            <div
              className={`nodes-palette-wrap ${sidebarOpen ? 'is-open' : 'is-closed'}`}
              aria-hidden={!sidebarOpen}
              inert={!sidebarOpen}
            >
              <Sidebar onOpenCredentials={() => navigate('/credentials')} />
            </div>
            {!debuggerOpen && !historyDrawerOpen && !smithOpen && (
              <button
                type="button"
                className={`sidebar-unhide-btn ${sidebarOpen ? 'is-hidden' : ''}`}
                onClick={handleToggleSidebar}
                title="Open nodes palette (search & add nodes)"
                aria-label="Open nodes palette"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                  <line x1="12" y1="5" x2="12" y2="19" />
                  <line x1="5" y1="12" x2="19" y2="12" />
                </svg>
                <span>Nodes</span>
              </button>
            )}
          </ReactFlowProvider>
          {debuggerOpen && (
            <>
              <div className="debugger-backdrop" onClick={() => setDebuggerOpen(false)} />
              <div className="debugger-drawer">
                <ExecutionInspector onClose={() => setDebuggerOpen(false)} />
              </div>
            </>
          )}
          {smithOpen && (
            <SmithDrawer isOpen={smithOpen} onClose={() => setSmithOpen(false)} />
          )}
          <WorkflowTestsModal
            isOpen={testsOpen}
            onClose={() => setTestsOpen(false)}
            workflowId={id}
            workflowName={workflow?.name}
          />
          <StepDataModal />
        </div>
      </div>
    </div>
  )
}


