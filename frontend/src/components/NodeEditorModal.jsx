// NodeEditorModal: centered node editor with three-panel layout.
// Left: INPUT — upstream data (JSON/Table/Schema)
// Center: PARAMETERS — node configuration form (JsonForm)
// Right: OUTPUT — execution results (JSON/Table/Schema)
// Header: node icon + name, connector, operation, Execute/Save/Close buttons.

import React, { useEffect, useMemo, useState, useCallback, useRef, Suspense, lazy, isValidElement } from 'react'
import { createPortal } from 'react-dom'
import { useNavigate } from 'react-router-dom'
import { useWorkflowStore } from '../stores/workflowStore'
import { useExecutionStore } from '../stores/executionStore'
import { useUiStore } from '../stores/uiStore'
import { useCredentialStore } from '../stores/credentialStore'
import { api } from '../api'
import OutputPanel from './OutputPanel'
import InputPanel from './InputPanel'
import Button from './shared/Button'
import Tabs from './shared/Tabs'
import Status from './shared/Status'
import { NodeIcon } from './NodeIcons'
import ExpressionHelper from './ExpressionHelper'
import NodeAutoRepair from './NodeAutoRepair'
import NodeAIAssist from './NodeAIAssist'
import './parameters/DynamicNodeConfigPanel.css'
import './NodeEditorStandalone.css'

import { resolveNodeEditor, lazyEditor } from '../utils/nodeEditorRegistry'
import {
  IDEMPOTENCY_LABEL,
  IDEMPOTENCY_HINT,
  NODE_COLORS,
} from '../utils/nodeConstants'
import { CollapsibleSection, OpSafetyHint } from './shared/CollapsibleSection'
import { PARAM_INSERT_EVENT, insertExpressionIntoField, isEditableParameterField } from '../utils/parameterInsert'
import { compareSemver } from '../utils/connectorVersioning'

export function NodeConnectorVersionMeta({
  connectorKey = '',
  connectorVersion = '',
  latestVersion = '',
  updateAvailable = false,
  deferred = false,
  onReview = null,
}) {
  if (!connectorKey) return null
  const showVersion = Boolean(connectorVersion)
  const showUpdate = Boolean(updateAvailable && latestVersion && !deferred)
  if (!showVersion && !showUpdate) return null
  return (
    <>
      {showVersion && (
        <span
          className={`nem-version-chip ${showUpdate ? 'has-update' : ''}`}
          title={`Connector version pinned to this node: v${connectorVersion}`}
        >
          v{connectorVersion}
        </span>
      )}
      {showUpdate && (
        <button
          type="button"
          className="nem-update-chip"
          onClick={onReview}
          title={`Update ${connectorKey.replaceAll('_', ' ')} to v${latestVersion}. Opens connector version management.`}
        >
          <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 3v12" />
            <path d="m7 10 5 5 5-5" />
            <path d="M5 21h14" />
          </svg>
          Update v{latestVersion}
        </button>
      )}
    </>
  )
}

function NodeCredentialBlock({ node, credTypes, credentials, onChange }) {
  const connected = credTypes.filter((type) => Boolean(node?.credentials?.[type])).length
  const matches = (credType) => {
    const wanted = (credType || '').toLowerCase()
    if (!wanted) return []
    return credentials.filter((c) => {
      const cType = (c.type || c.type_key || '').toLowerCase()
      return cType === wanted || cType.includes(wanted) || wanted.includes(cType)
    })
  }
  return (
    <div className="dncp-credential-section" data-testid="nem-credential-section" style={{ marginBottom: 12 }}>
      <div className="dncp-credential-header">
        <div className="dncp-credential-title">
          <span>Authentication</span>
          <span className={`dncp-status-badge ${connected === credTypes.length ? 'dncp-status-connected' : 'dncp-status-missing'}`}>
            <span className="dncp-status-dot" />
            {connected === credTypes.length
              ? 'Connected'
              : connected > 0
                ? `${connected}/${credTypes.length} set`
                : 'Missing'}
          </span>
        </div>
        <span style={{ fontSize: '11px', color: 'var(--text-dim, #94a3b8)' }}>
          {credTypes.join(', ')}
        </span>
      </div>
      {credTypes.map((type) => {
        const options = matches(type)
        const value = node?.credentials?.[type] || ''
        return (
          <div className="dncp-credential-picker" key={type}>
            <label className="dncp-field-label" htmlFor={`nem-cred-${type}`}>Credential</label>
            <select
              id={`nem-cred-${type}`}
              className="dncp-credential-select"
              value={value}
              aria-label={`${type} credential`}
              onChange={(e) => onChange(type, e.target.value)}
              data-testid={`nem-credential-select-${type}`}
            >
              <option value="">-- Select {type} credential --</option>
              {options.map((c) => (
                <option key={c.id} value={c.id}>{c.name || `${type} connection`}</option>
              ))}
            </select>
            {options.length === 0 && (
              <span className="dncp-field-hint">
                No {type} credential exists in this workspace yet - create one from the Credentials page.
              </span>
            )}
          </div>
        )
      })}
    </div>
  )
}

export function NodeExecutionSettings({ node, meta, setSetting }) {
  const retries = Number(node.settings?.retry_max_attempts ?? 0)
  const idem = meta?.idempotency ? String(meta.idempotency).replace(/-/g, '_') : ''
  return (
    <>
      <CollapsibleSection title="Execution" defaultOpen={true}>
        <label className="check">
          <input
            type="checkbox"
            checked={Boolean(node.settings?.continue_on_error)}
            onChange={(e) => setSetting('continue_on_error', e.target.checked)}
          />
          Continue on error
        </label>
        <label>
          Timeout (seconds)
          <input
            type="number"
            min={0}
            value={node.settings?.timeout_seconds ?? 0}
            onChange={(e) => setSetting('timeout_seconds', Number(e.target.value))}
          />
        </label>
        <label>
          Retries (extra attempts after a transient failure)
          <input
            type="number"
            min={0}
            max={10}
            value={node.settings?.retry_max_attempts ?? 0}
            onChange={(e) => setSetting('retry_max_attempts', Number(e.target.value) || 0)}
          />
        </label>
        <label>
          Retry backoff (seconds, doubles each attempt)
          <input
            type="number"
            min={0}
            value={node.settings?.retry_backoff_seconds ?? 2}
            onChange={(e) => setSetting('retry_backoff_seconds', Number(e.target.value) || 0)}
          />
        </label>
        {retries > 0 && idem && (
          <p className={`hint ${idem === 'idempotent' ? '' : 'retry-risky'}`}>
            {idem === 'idempotent' &&
              'Retries are safe: this node is idempotent. Only transient errors (network, timeouts) retry — never invalid params or credentials.'}
            {idem === 'conditionally_idempotent' &&
              'Retries only duplicate side effects for non-read-only runs (POST/PATCH, INSERT/UPDATE/DELETE).'}
            {idem === 'non_idempotent' &&
              'This node is not idempotent — retries may duplicate side effects (emails sent, model calls billed, rows written).'}
          </p>
        )}
      </CollapsibleSection>
      <p className="hint">Only settings mapped to the execution engine are persisted.</p>
    </>
  )
}

export function NodeEditorModalDialog({ onClosed }) {
  const navigate = useNavigate()
  const nodeEditorOpen = useUiStore((s) => s.nodeEditorOpen)
  const activeTab = useUiStore((s) => s.nodeEditorTab)
  const setNodeEditorTab = useUiStore((s) => s.setNodeEditorTab)
  const close = useUiStore((s) => s.closeNodeEditor)
  const selectedId = useUiStore((s) => s.selectedNodeId)
  const [settingsTab, setSettingsTab] = useState(false)

  const nodes = useWorkflowStore((s) => s.nodes)
  const edges = useWorkflowStore((s) => s.edges)
  const catalog = useWorkflowStore((s) => s.catalog)
  const workflow = useWorkflowStore((s) => s.workflow)
  const versions = useWorkflowStore((s) => s.versions)
  const updateNode = useWorkflowStore((s) => s.updateNode)
  const deleteNodes = useWorkflowStore((s) => s.deleteNodes)
  const duplicateNodes = useWorkflowStore((s) => s.duplicateNodes)
  const credentials = useCredentialStore((s) => s.credentials)
  const credentialTypes = useCredentialStore((s) => s.types)

  const executionId = useExecutionStore((s) => s.executionId)
  const trace = useExecutionStore((s) => s.trace)
  const results = useExecutionStore((s) => s.results)
  const nodeStatuses = useExecutionStore((s) => s.nodeStatuses)
  const runPreview = useExecutionStore((s) => s.runPreview)
  const executionStatus = useExecutionStore((s) => s.status)
  const executionError = useExecutionStore((s) => s.error)
  const traceLoading = useExecutionStore((s) => s.traceLoading)
  const ensureTrace = useExecutionStore((s) => s.ensureTrace)

  const [mapping, setMapping] = useState([])
  const [_upstreamData, setUpstreamData] = useState(null)
  const [outputData, setOutputData] = useState(null)
  const [executing, setExecuting] = useState(false)
  const executingRef = useRef(false)
  const [execError, setExecError] = useState(null)
  const [showAutoRepair, setShowAutoRepair] = useState(false)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [closing, setClosing] = useState(false)
  const [visible, setVisible] = useState(false)
  const [fullMetaState, setFullMetaState] = useState({ type: null, data: null })
  const [connectorInstallationState, setConnectorInstallationState] = useState({ key: '', data: null })
  const modalRef = useRef(null)
  const previousFocusRef = useRef(null)
  const prevParamsRef = useRef(null)
  const prevNodeIdRef = useRef(null)
  const paramsPanelRef = useRef(null)
  const lastParamFieldRef = useRef(null)

  const flowNode = nodes.find((n) => n.id === selectedId)
  const node = flowNode?.data?.node
  const catalogMeta = useMemo(
    () => (node ? catalog.find((n) => n.type === node.type) : null),
    [catalog, node],
  )
  // The editor catalog is compact: fields/operations are fetched only for
  // the node being edited instead of shipping them for all 487 node types.
  const needsFullMeta = Boolean(
    node && catalogMeta && !Array.isArray(catalogMeta.fields) && !catalogMeta.operations
  )

  useEffect(() => {
    if (nodeEditorOpen && executionId && ensureTrace) ensureTrace()
  }, [nodeEditorOpen, executionId, ensureTrace])
  useEffect(() => {
    if (!node?.type || !needsFullMeta) return undefined
    let active = true
    api
      .getNodeParameters(node.type)
      .then((data) => {
        if (active && data) setFullMetaState({ type: node.type, data })
      })
      .catch(() => { })
    return () => { active = false }
  }, [node?.type, needsFullMeta])
  const fullMeta = fullMetaState.type === node?.type ? fullMetaState.data : null
  const meta = useMemo(
    () => (fullMeta ? { ...catalogMeta, ...fullMeta } : catalogMeta),
    [catalogMeta, fullMeta],
  )
  const schema = meta?.parameters_schema
  const credTypes = meta?.credential_types || []
  const connectorKey = meta?.connector_key || (catalogMeta?.is_connector ? node?.type : '') || ''
  const workflowWorkspaceId = workflow?.workspace_id || ''
  const connectorInstallationKey = `${connectorKey}::${workflowWorkspaceId}`

  useEffect(() => {
    if (!nodeEditorOpen || !connectorKey) return undefined
    let alive = true
    const requestKey = connectorInstallationKey
    const load = () => {
      api
        .getConnectorInstallation(connectorKey, workflowWorkspaceId, { brief: true })
        .then((data) => {
          if (alive) setConnectorInstallationState({ key: requestKey, data: data || null })
        })
        .catch(() => {
          if (alive) setConnectorInstallationState({ key: requestKey, data: null })
        })
    }
    load()
    const onVersionsChanged = () => load()
    window.addEventListener('connector-versions-changed', onVersionsChanged)
    return () => {
      alive = false
      window.removeEventListener('connector-versions-changed', onVersionsChanged)
    }
  }, [nodeEditorOpen, connectorKey, workflowWorkspaceId, connectorInstallationKey])

  const connectorInstallation = connectorKey && connectorInstallationState.key === connectorInstallationKey
    ? connectorInstallationState.data
    : null
  const nodeConnectorVersion = connectorKey
    ? (node?.connector_version || connectorInstallation?.current_version || '')
    : ''
  const latestConnectorVersion = connectorInstallation?.latest_active_version
    || connectorInstallation?.latest_version
    || ''
  const connectorUpdateAvailable = Boolean(
    connectorInstallation && (
      (connectorInstallation.user_update_available && !connectorInstallation.update_deferred)
      || (
        nodeConnectorVersion
        && latestConnectorVersion
        && compareSemver(latestConnectorVersion, nodeConnectorVersion) > 0
      )
    ),
  )

  const incomingEdges = useMemo(() => edges?.filter((e) => e.target === selectedId) || [], [edges, selectedId])
  const upstreamNode = useMemo(() => {
    if (incomingEdges.length === 0) return null
    const sourceId = incomingEdges[0].source
    return nodes.find((n) => n.id === sourceId) || null
  }, [incomingEdges, nodes])

  useEffect(() => {
    setConfirmDelete(false)
    setShowAutoRepair(false)
  }, [selectedId])

  // Remember the parameter field the user last focused, so clicking an input
  // JSON item afterwards can insert its expression into that field.
  useEffect(() => {
    if (!nodeEditorOpen) lastParamFieldRef.current = null
  }, [nodeEditorOpen, selectedId, settingsTab])

  useEffect(() => {
    const onInsertExpression = (event) => {
      const expression = event.detail?.expression
      const field = lastParamFieldRef.current
      if (!expression || !field || !field.isConnected) return
      if (!field.closest('.nem-params')) return
      if (insertExpressionIntoField(field, expression)) {
        event.preventDefault()
      }
    }
    window.addEventListener(PARAM_INSERT_EVENT, onInsertExpression)
    return () => window.removeEventListener(PARAM_INSERT_EVENT, onInsertExpression)
  }, [])

  const handleParamsFocus = useCallback((event) => {
    // AI Assist lives inside the parameters panel but its inputs must not
    // steal the "last focused parameter field" used for expression insert.
    if (event.target.closest?.('.naa-container')) return
    if (isEditableParameterField(event.target)) {
      lastParamFieldRef.current = event.target
    }
  }, [])

  const handleParamsDragOver = useCallback((event) => {
    const types = event.dataTransfer?.types || []
    if (types.includes('application/flowsmith-variable') || types.includes('text/plain')) {
      event.preventDefault()
      event.dataTransfer.dropEffect = 'copy'
    }
  }, [])

  const handleParamsDrop = useCallback((event) => {
    let expression = ''
    const raw = event.dataTransfer?.getData('application/flowsmith-variable')
    if (raw) {
      try {
        expression = JSON.parse(raw)?.expr || ''
      } catch {
        expression = ''
      }
    }
    if (!expression) {
      const text = event.dataTransfer?.getData('text/plain') || ''
      if (text.startsWith('{{')) expression = text
    }
    if (!expression) return
    const target = event.target?.closest?.('input, textarea, [contenteditable="true"]') || lastParamFieldRef.current
    if (!target || !target.closest('.nem-params')) return
    if (insertExpressionIntoField(target, expression)) {
      event.preventDefault()
      event.stopPropagation()
      lastParamFieldRef.current = target
    }
  }, [])

  // Animate open/close
  useEffect(() => {
    if (nodeEditorOpen) {
      previousFocusRef.current = document.activeElement
      setVisible(true)
      setClosing(false)
      requestAnimationFrame(() => {
        modalRef.current?.focus()
      })
    } else if (visible) {
      setClosing(true)
      const t = setTimeout(() => {
        setVisible(false)
        setClosing(false)
        previousFocusRef.current?.focus()
        onClosed?.()
      }, 200)
      return () => clearTimeout(t)
    }
  }, [nodeEditorOpen, visible, onClosed])

  // Reset Parameters/Settings sub-tab when opening a different node
  useEffect(() => {
    setSettingsTab(false)
  }, [selectedId, nodeEditorOpen])

  // Load upstream fields
  useEffect(() => {
    setMapping([])
    setUpstreamData(null)
    setOutputData(null)
    setExecError(null)
    if (!workflow?.id || !selectedId || !nodeEditorOpen) return
    let alive = true
    api
      .upstreamFields(workflow.id, selectedId)
      .then((data) => {
        if (!alive) return
        setMapping(data.fields || [])
      })
      .catch(() => { })
    return () => { alive = false }
  }, [workflow?.id, selectedId, nodeEditorOpen])

  // Load upstream data from the most recent execution trace
  useEffect(() => {
    if (!nodeEditorOpen || !selectedId) {
      setUpstreamData(null)
      setOutputData(null)
      return
    }
    const step = trace.find((s) => s.node_id === selectedId)
    const fullOutput = (results?.outputs && results.outputs[selectedId]) || null
    const fullInput = (results?.inputs && results.inputs[selectedId]) || null
    if (step || fullOutput || fullInput) {
      setUpstreamData(step?.full_inputs || fullInput || step?.inputs || null)
      setOutputData(step?.full_outputs || fullOutput || step?.outputs || null)
    } else {
      if (upstreamNode) {
        const upStep = trace.find((s) => s.node_id === upstreamNode.id)
        const upFull = (results?.outputs && results.outputs[upstreamNode.id]) || null
        setUpstreamData(upStep?.full_outputs || upFull || upStep?.outputs || null)
      } else {
        setUpstreamData(null)
      }
      setOutputData(null)
    }
  }, [nodeEditorOpen, selectedId, trace, results, upstreamNode])

  // Invalidate stale output when Resource/Object/Operation/SOQL changes — prevents showing old Account data for Recruitment__c
  useEffect(() => {
    if (!nodeEditorOpen || !node) return
    const key = JSON.stringify({ r: node.parameters?.resource, o: node.parameters?.object_name, op: node.parameters?.operation, q: node.parameters?.soql })
    if (prevNodeIdRef.current !== selectedId) {
      prevNodeIdRef.current = selectedId
      prevParamsRef.current = key
      return
    }
    if (prevParamsRef.current !== key) {
      prevParamsRef.current = key
      // Params changed on this node — old output is stale, clear it
      setOutputData(null)
      setExecError(null)
    }
  }, [node?.parameters?.resource, node?.parameters?.object_name, node?.parameters?.operation, node?.parameters?.soql, nodeEditorOpen, node, selectedId])

  const workflowActive = Boolean(workflow?.active)
  const executionWideError = !trace.length && executionStatus === 'failed' ? executionError : null
  const nodeStatus = nodeStatuses[selectedId]
  const executionInProgress = !nodeStatus && (executionStatus === 'queued' || executionStatus === 'running')
  const status = nodeStatus || (executionWideError ? 'failed' : executionInProgress ? executionStatus : undefined)
  const preview = runPreview[selectedId]
  const stepTrace = trace.find((s) => s.node_id === selectedId)
  const stepErr = stepTrace?.error
  const rawError = execError || stepErr || preview?.error || executionWideError
    || (status === 'failed' || status === 'error' ? (preview?.note || 'Execution failed') : null)
  const effectiveError = typeof rawError === 'object' && rawError !== null && !isValidElement(rawError)
    ? (rawError.message || (rawError.code ? `${rawError.code}: ${JSON.stringify(rawError.details || rawError)}` : JSON.stringify(rawError)))
    : rawError
  const operation = node?.parameters?.operation
  const connectorName = meta?.display_name || node?.type || 'Node'

  // ---- editor resolution -------------------------------------------------
  // Declarative lookup: dedicated editor if the node type has one, otherwise
  // the schema-driven DynamicNodeConfigPanel. Every node therefore gets a
  // configuration panel without adding another conditional branch.
  const editorKind = useMemo(() => {
    const resolved = resolveNodeEditor(node?.type)
    return resolved ? resolved.kind : 'dynamic'
  }, [node?.type])

  const EditorComponent = useMemo(() => {
    if (!node?.type) return null
    return lazyEditor(node.type)
  }, [node?.type])

  const PrePanel = useMemo(() => {
    const load = node?.type === 'data_table' ? lazy(() => import('./DataTableDiscovery')) : null
    return load
  }, [node?.type])

  // Props shared by every purpose-built editor.
  const editorBaseProps = useMemo(
    () => ({
      node,
      onParamsChange: handleParamsChange,
      mapping,
      onPreview: previewExpression,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [node, mapping],
  )

  // Some dedicated editors need credential plumbing too.
  const CREDENTIAL_AWARE_EDITORS = useMemo(
    () => new Set(['salesforce', 'dynamics_crm', 'ai', 'http_request']),
    [],
  )

  // Editors that already render their own credential picker. Dynamic
  // connectors get one from DynamicNodeConfigPanel; these dedicated editors
  // render theirs inside their own form.
  const editorOwnsCredentials = useMemo(
    () =>
      editorKind === 'dynamic' ||
      ['ai', 'http_request', 'webhook', 'flowsmith.data_load', 'data_load', 'csv_parser'].includes(node?.type) ||
      Boolean(node?.type?.endsWith('_trigger')),
    [editorKind, node?.type],
  )

  // Salesforce, Dynamics, and other dedicated editors without a credential
  // control get one at the top of Parameters, matching the connector layout.
  const showTopCredentialBlock = !editorOwnsCredentials && credTypes.length > 0

  const dedicatedEditorProps = useMemo(() => {
    const base = { ...editorBaseProps }
    if (CREDENTIAL_AWARE_EDITORS.has(node?.type)) {
      base.credentials = credentials
      base.onCredentialChange = setCredential
    }
    if (node?.type === 'filter') {
      base.onSettingsChange = setSetting
      base.tab = 'parameters'
    }
    if (node?.type === 'webhook' || node?.type?.endsWith('_trigger')) {
      base.workflowId = workflow?.id
    }
    if (node?.type === 'http_request') {
      base.inputData = _upstreamData
      base.credentialTypes = credentialTypes
      base.upstreamNodeId = upstreamNode?.id || null
    }
    if (node?.type === 'schedule') {
      // Schedule editor only takes node + onParamsChange.
      return { node, onParamsChange: handleParamsChange }
    }
    if (node?.type === 'execute_workflow_trigger') {
      return { node, onParamsChange: handleParamsChange }
    }
    return base
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editorBaseProps, node?.type, credentials, workflow?.id, credentialTypes, _upstreamData, upstreamNode?.id])

  async function previewExpression(expression) {
    return api.previewExpression(workflow.id, { expression, node_id: selectedId })
  }

  // A single-step run must use the exact parameters visible in the editor.
  // save() returns null when another save is already in flight, so wait for
  // that save, then flush any edits made while it was running.
  async function persistWorkflowBeforeRun() {
    for (let attempt = 0; attempt < 4; attempt += 1) {
      const state = useWorkflowStore.getState()
      if (state.saving) {
        await new Promise((resolve) => {
          const unsubscribe = useWorkflowStore.subscribe((next) => {
            if (!next.saving) {
              unsubscribe()
              resolve()
            }
          })
        })
        continue
      }
      if (state.error) throw new Error(state.error)
      if (!state._dirty) return
      await state.save()
    }
    throw new Error('Workflow changes could not be saved before execution.')
  }

  // Execute single step — always use current workflow params (save first), run node fresh
  const handleExecuteStep = useCallback(async (_options = {}) => {
    if (!workflow?.id || !selectedId || Boolean(useWorkflowStore.getState().workflow?.active)) return null
    // One step execution at a time per editor. This guards rapid
    // double-clicks and secondary triggers (Test Step, Output panel,
    // self-healing retest) before React has re-rendered the disabled state.
    if (executingRef.current) return null
    executingRef.current = true
    setExecuting(true)
    setExecError(null)
    // Clear stale output immediately
    setOutputData(null)
    try {
      // Ensure latest parameters and credentials are saved before execution
      try {
        await persistWorkflowBeforeRun()
      } catch (saveErr) {
        setExecError(saveErr.message || 'Could not save the workflow before execution.')
        return null
      }
      const result = await api.runNode(workflow.id, selectedId, executionId)
      if (result?.execution_id) {
        await useExecutionStore.getState().load(result.execution_id)
      }
      return result
    } catch (err) {
      const issues = err?.details?.issues
      if (Array.isArray(issues) && issues.length > 0) {
        const formatted = issues
          .map((i) => (i.node_id ? `[${i.node_id}] ${i.message}` : i.message))
          .join('; ')
        setExecError(formatted || err.message || String(err))
      } else {
        setExecError(err?.message || String(err))
      }
      return null
    } finally {
      executingRef.current = false
      setExecuting(false)
    }
  }, [workflow?.id, selectedId, executionId])

  // The execution detail payload is a 50-item preview. When the user opens a
  // truncated records array, fetch that one node's complete stored output.
  const handleLoadFullOutput = useCallback(async () => {
    if (!executionId || !selectedId) return null
    try {
      const result = await api.getExecutionNodeOutput(executionId, selectedId)
      return result?.output ?? null
    } catch (err) {
      // Older deployments may not have the per-node output endpoint yet.
      // Fall back to the existing full-execution endpoint for this node only.
      if (err?.status !== 404) throw err
      const execution = await api.getExecution(executionId, true)
      const output = execution?.results?.outputs?.[selectedId]
      if (!output) throw err
      return output
    }
  }, [executionId, selectedId])

  const dynamicPanelProps = useMemo(
    () => ({
      node,
      meta,
      onParamsChange: handleParamsChange,
      onSettingsChange: setSetting,
      credentials,
      onCredentialChange: setCredential,
      mapping,
      onPreview: previewExpression,
      inputData: _upstreamData,
      executing,
      onExecuteStep: workflow?.id && selectedId && !workflowActive ? handleExecuteStep : undefined,
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [node, meta, credentials, mapping, workflow?.id, workflowActive, selectedId, _upstreamData, executing, handleExecuteStep],
  )

  const handleClose = useCallback(() => {
    if (closing) return
    setClosing(true)
    setTimeout(() => {
      close()
      setVisible(false)
      setClosing(false)
      previousFocusRef.current?.focus()
    }, 200)
  }, [closing, close])

  // Focus trap
  useEffect(() => {
    if (!visible || closing) return
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        handleClose()
        return
      }
      if (e.key === 'Tab') {
        const modal = modalRef.current
        if (!modal) return
        const focusable = modal.querySelectorAll(
          'button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
        )
        if (focusable.length === 0) return
        const first = focusable[0]
        const last = focusable[focusable.length - 1]
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault()
          last.focus()
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault()
          first.focus()
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [visible, closing, handleClose])

  // Execute all nodes up to this one (or up to specified upstream node)
  const handleExecutePrevious = useCallback(async (targetNodeId) => {
    if (!workflow?.id || !selectedId || Boolean(useWorkflowStore.getState().workflow?.active)) return
    if (executingRef.current) return
    executingRef.current = true
    setExecuting(true)
    setExecError(null)
    try {
      try {
        await persistWorkflowBeforeRun()
      } catch (saveErr) {
        setExecError(saveErr.message || 'Could not save the workflow before execution.')
        return
      }
      const target = (typeof targetNodeId === 'string' && targetNodeId)
        ? targetNodeId
        : (upstreamNode?.id || selectedId)
      const result = await api.runToNode(workflow.id, target)
      if (result?.execution_id) {
        await useExecutionStore.getState().load(result.execution_id)
      }
    } catch (err) {
      setExecError(err.message || String(err))
    } finally {
      executingRef.current = false
      setExecuting(false)
    }
  }, [workflow?.id, selectedId, upstreamNode])

  if (!visible && !nodeEditorOpen) return null
  if (!flowNode || !node) return null

  function setSetting(key, value) {
    updateNode(node.id, { settings: { ...(node.settings || {}), [key]: value } })
  }

  function setCredential(type, id) {
    const creds = { ...(node.credentials || {}) }
    if (id) creds[type] = id
    else delete creds[type]
    updateNode(node.id, { credentials: creds })
  }

  function handleParamsChange(newParams) {
    updateNode(node.id, { parameters: newParams })
  }

  function handleAIAssistApplyParameters(nextParams) {
    updateNode(node.id, { parameters: nextParams })
    setExecError(null)
  }

  function handleAIAssistInsertExpression(expression) {
    const field = lastParamFieldRef.current
    if (
      field &&
      field.isConnected &&
      field.closest('.nem-params') &&
      insertExpressionIntoField(field, expression)
    ) {
      return true
    }
    try {
      navigator.clipboard?.writeText(expression)
    } catch {
      // Clipboard access can be blocked; the caller still shows the value.
    }
    return false
  }

  if (typeof document === 'undefined') return null

  return createPortal(
    <div
      className={`node-editor-overlay ${closing ? 'closing' : ''}`}
      onClick={handleClose}
    >
      <div
        className={`node-editor-modal ${closing ? 'closing' : ''}`}
        onClick={(e) => e.stopPropagation()}
        ref={modalRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={`Edit ${connectorName}`}
      >
        {/* Header */}
        <header className="nem-header">
          <div className="nem-title">
            <span className="nem-icon">
              <NodeIcon type={node.type} icon={node.settings?.icon || meta?.icon} size={32} />
            </span>
            <div className="nem-title-text">
              <div className="nem-title-row">
                <h2>{node.settings?.label || meta?.display_name || node.name || node.type}</h2>
                <span className="nem-node-id-badge">{node.id}</span>
              </div>
              <span className="nem-connector-meta">
                {node.settings?.label && meta?.display_name && (
                  <span className="nem-connector-type" style={{ color: '#6ee7b7', marginRight: 4 }}>
                    {meta.display_name}
                  </span>
                )}
                {meta?.category && <span className="nem-category">{meta.category}</span>}
                {operation && <span className="nem-operation">{operation}</span>}
                {connectorKey && (
                  <NodeConnectorVersionMeta
                    connectorKey={connectorKey}
                    connectorVersion={nodeConnectorVersion}
                    latestVersion={latestConnectorVersion}
                    updateAvailable={connectorUpdateAvailable}
                    deferred={Boolean(connectorInstallation?.update_deferred)}
                    onReview={() => {
                      const params = new URLSearchParams({ tab: 'versions', connector: connectorKey })
                      const ws = connectorInstallation?.workspace_id || workflow?.workspace_id
                      if (ws) params.set('workspace', ws)
                      handleClose()
                      navigate(`/integrations?${params.toString()}`)
                    }}
                  />
                )}
              </span>
            </div>
            {status && (
              <div className="nem-title-status">
                {preview?.durationMs != null && (
                  <span className="nem-duration">
                    {preview.durationMs < 1000
                      ? `${Math.round(preview.durationMs)}ms`
                      : `${(preview.durationMs / 1000).toFixed(1)}s`}
                  </span>
                )}
                <Status status={status} live />
              </div>
            )}
          </div>
          <div className="nem-actions">
            <Button
              variant="ghost"
              onClick={handleExecutePrevious}
              disabled={executing || workflowActive}
              title={workflowActive ? 'Workflow is active — deactivate it to run steps manually' : 'Execute all nodes up to this one'}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
            >
              {executing ? (
                '…'
              ) : (
                <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3" /></svg>
              )}
              <span>Previous</span>
            </Button>
            <Button
              variant="primary"
              onClick={handleExecuteStep}
              disabled={executing || workflowActive}
              title={workflowActive ? 'Workflow is active — deactivate it to run steps manually' : 'Execute this node only'}
              style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}
            >
              {executing ? (
                '…'
              ) : (
                <svg width="10" height="10" viewBox="0 0 24 24" fill="currentColor"><polygon points="5 3 19 12 5 21 5 3" /></svg>
              )}
              <span>Execute Step</span>
            </Button>
            <Button variant="ghost" className="nem-close" onClick={handleClose} title="Close (Esc)" aria-label="Close" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
            </Button>
          </div>
        </header>

        {/* Responsive Panel Navigation Bar (< 1150px) */}
        <nav className="nem-panel-nav" role="tablist" aria-label="Editor Panels">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'input'}
            className={`nem-panel-nav-btn ${activeTab === 'input' ? 'active' : ''}`}
            onClick={() => setNodeEditorTab('input')}
          >
            <span className="nem-panel-nav-dot" />
            Input
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'parameters'}
            className={`nem-panel-nav-btn ${activeTab === 'parameters' ? 'active' : ''}`}
            onClick={() => setNodeEditorTab('parameters')}
          >
            <span className="nem-panel-nav-dot" />
            Parameters
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'output'}
            className={`nem-panel-nav-btn ${activeTab === 'output' ? 'active' : ''}`}
            onClick={() => setNodeEditorTab('output')}
          >
            <span className="nem-panel-nav-dot" />
            Output
            {outputData && <span className="nem-panel-nav-badge">Data</span>}
          </button>
        </nav>

        {effectiveError && !showAutoRepair && (
          <div className="nem-error-banner" role="alert">
            <div className="nem-error-banner-left">
              <span className="nem-error-banner-icon" aria-hidden="true">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#f87171" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <path d="m21.73 18-8-14a2 2 0 0 0-3.48 0l-8 14A2 2 0 0 0 4 21h16a2 2 0 0 0 1.73-3Z" />
                  <line x1="12" y1="9" x2="12" y2="13" />
                  <line x1="12" y1="17" x2="12.01" y2="17" />
                </svg>
              </span>
              <div className="nem-error-banner-text">
                <strong className="nem-error-banner-title">Execution failed:</strong>
                <span className="nem-error-banner-msg" title={effectiveError}>
                  {effectiveError}
                </span>
              </div>
            </div>

            <div className="nem-error-banner-actions">
              <button
                type="button"
                className="nem-error-repair-btn"
                onClick={() => setShowAutoRepair(true)}
                title="Diagnose root cause with Flowsmith AI"
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" /></svg>
                <span>Flowsmith AI Self-Healing Diagnostic</span>
              </button>
              <button
                type="button"
                className="nem-error-view-btn"
                onClick={() => setNodeEditorTab('output')}
                title="Open Output tab to see response body, headers, and trace"
              >
                <span>View Output</span>
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M5 12h14" /><path d="m12 5 7 7-7 7" /></svg>
              </button>
              <button
                type="button"
                className="nem-error-dismiss-btn"
                onClick={() => {
                  setExecError(null)
                  useExecutionStore.getState().clearNodeError?.(selectedId)
                }}
                title="Dismiss error notice"
                aria-label="Dismiss error notice"
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="6" x2="6" y2="18" /><line x1="6" y1="6" x2="18" y2="18" /></svg>
              </button>
            </div>
          </div>
        )}

        {showAutoRepair && effectiveError && (
          <NodeAutoRepair
            workflowId={workflow?.id}
            node={node ? { ...node, id: node.id || selectedId } : null}
            errorMessage={
              typeof rawError === 'object' && rawError?.details?.body
                ? `${effectiveError} — Response: ${typeof rawError.details.body === 'object' ? JSON.stringify(rawError.details.body) : rawError.details.body}`
                : effectiveError
            }
            onClose={() => setShowAutoRepair(false)}
            onApplyFix={async (suggestedParams, retest) => {
              updateNode(selectedId, { parameters: suggestedParams })
              setShowAutoRepair(false)
              setExecError(null)
              useExecutionStore.getState().clearNodeError?.(selectedId)
              try {
                await useWorkflowStore.getState().save()
              } catch (e) {
                console.error('Failed to save repaired workflow', e)
              }
              if (retest) {
                setTimeout(() => {
                  handleExecuteStep({ forceFresh: true })
                }, 150)
              }
            }}
          />
        )}

        {status === 'skipped' && (
          <div className="nem-stop-notice nem-stop-skipped">
            <span className="nem-stop-icon">⊘</span>
            <div className="nem-stop-content">
              <strong>Step Skipped: No Input Data Arrived</strong>
              <p>{preview?.note || 'This node was skipped because no data arrived from upstream node(s). The workflow stopped before this point.'}</p>
            </div>
          </div>
        )}

        {status === 'success' && preview?.outputCount === 0 && (
          <div className="nem-stop-notice nem-stop-zero">
            <span className="nem-stop-icon" style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'center' }}>
              <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect width="14" height="14" x="5" y="5" rx="2" /></svg>
            </span>
            <div className="nem-stop-content">
              <strong>Workflow Stopped Here: 0 Output Items</strong>
              <p>This node executed successfully but produced 0 output items. Connected downstream nodes were not executed because there was no data to continue.</p>
            </div>
          </div>
        )}

        {/* Three-panel body */}
        <div className="nem-body">
          {/* INPUT panel - multi-node upstream tree */}
          <div
            className={`nem-panel nem-input ${activeTab === 'input' ? 'mobile-active' : ''}`}
            data-panel="input"
            aria-label="Input data"
          >
            <InputPanel
              currentNodeId={selectedId}
              nodes={nodes}
              edges={edges}
              catalog={catalog}
              trace={trace}
              results={results}
              runPreview={runPreview}
              executing={executing}
              onExecutePrevious={handleExecutePrevious}
            />
          </div>

          {/* PARAMETERS / SETTINGS panel */}
          <div
            className={`nem-panel nem-params ${activeTab === 'parameters' ? 'mobile-active' : ''}`}
            data-panel="parameters"
            aria-label="Parameters"
            ref={paramsPanelRef}
            onFocus={handleParamsFocus}
            onDragOver={handleParamsDragOver}
            onDrop={handleParamsDrop}
          >
            <div className="nem-panel-head">
              <h3>{settingsTab ? 'Settings' : 'Parameters'}</h3>
              <Tabs
                className="nem-panel-tabs"
                ariaLabel="Node configuration sections"
                value={settingsTab ? 'settings' : 'parameters'}
                onChange={(id) => setSettingsTab(id === 'settings')}
                tabs={[
                  { id: 'parameters', label: 'Parameters' },
                  { id: 'settings', label: 'Settings' },
                ]}
              />
            </div>
            <div className="nem-panel-body">
              {!settingsTab && (
                <p className="hint" style={{ margin: '0 0 12px', fontSize: 11.5 }}>
                  Tip: click a parameter field, then click or drag an input item to insert its expression.
                </p>
              )}
              {!settingsTab ? (
                <>
                  {showTopCredentialBlock && (
                    <NodeCredentialBlock
                      node={node}
                      credTypes={credTypes}
                      credentials={credentials}
                      onChange={(type, id) => {
                        setCredential(type, id)
                        setExecError(null)
                      }}
                    />
                  )}
                  {meta?.idempotency && (
                    <p className={`hint idempotency idem-${meta.idempotency}`} title={IDEMPOTENCY_HINT[meta.idempotency]}>
                      {IDEMPOTENCY_LABEL[meta.idempotency] || meta.idempotency}
                    </p>
                  )}
                  <NodeAIAssist
                    node={node}
                    workflowId={workflow?.id}
                    operation={operation}
                    onApplyParameters={handleAIAssistApplyParameters}
                    onInsertExpression={handleAIAssistInsertExpression}
                  />
                  {node.type === 'salesforce' && meta?.operations && (
                    <OpSafetyHint operation={operation} operations={meta.operations} />
                  )}

                  <Suspense fallback={<div className="panel-loading" style={{ padding: '24px', textAlign: 'center', opacity: 0.7 }}><p className="hint">Loading editor…</p></div>}>
                    {(() => {
                      const Editor = EditorComponent
                      if (!Editor) {
                        return (
                          <div className="nem-empty">
                            <p className="hint">Loading editor…</p>
                          </div>
                        )
                      }
                      if (editorKind === 'dedicated') {
                        return <Editor {...dedicatedEditorProps} />
                      }
                      // Schema-driven panel: rendered for every node type, with the
                      // discovery helper above it where the node declares one.
                      return (
                        <>
                          {PrePanel && <PrePanel node={node} onParamsChange={handleParamsChange} />}
                          {schema || meta?.operations || meta?.fields ? (
                            <Editor {...dynamicPanelProps} />
                          ) : (
                            <div className="nem-empty">
                              <div className="nem-empty-icon" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                                <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z" /><circle cx="12" cy="12" r="3" /></svg>
                              </div>
                              <p className="hint">No parameters defined for this node.</p>
                            </div>
                          )}
                        </>
                      )
                    })()}
                  </Suspense>

                  {node.type === 'webhook' && (
                    <CollapsibleSection title="Webhook URL" defaultOpen={true}>
                      <input
                        readOnly
                        className="nem-webhook-url"
                        value={`${window.location.origin}/api/webhooks/${node.parameters?.path || ''}`}
                        onFocus={(e) => e.target.select()}
                      />
                    </CollapsibleSection>
                  )}

                  <>
                    <CollapsibleSection title="Appearance" defaultOpen={false}>
                      <div style={{ display: 'flex', gap: 12, alignItems: 'flex-start' }}>
                        <label
                          style={{
                            width: 80,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          Icon
                          <input
                            value={node.settings?.icon || ''}
                            placeholder={meta?.icon || ''}
                            maxLength={6}
                            onChange={(e) => setSetting('icon', e.target.value)}
                            style={{
                              width: '100%',
                              boxSizing: 'border-box',
                              textAlign: 'center',
                              fontSize: 18,
                            }}
                            title="Custom icon for this node"
                          />
                        </label>
                        <label
                          style={{
                            flex: 1,
                            minWidth: 0,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 4,
                          }}
                        >
                          Custom label
                          <input
                            value={node.settings?.label || ''}
                            placeholder={meta?.display_name || node.type}
                            onChange={(e) => setSetting('label', e.target.value)}
                            style={{ width: '100%', boxSizing: 'border-box' }}
                          />
                        </label>
                      </div>
                      <label
                        style={{
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 4,
                          marginTop: 10,
                        }}
                      >
                        Colour
                        <select
                          value={node.settings?.color || ''}
                          onChange={(e) => setSetting('color', e.target.value)}
                          style={{ width: '100%', boxSizing: 'border-box' }}
                        >
                          {NODE_COLORS.map((c) => (
                            <option key={c.value} value={c.value}>{c.label}</option>
                          ))}
                        </select>
                      </label>
                    </CollapsibleSection>

                  </>

                  <div className="panel-actions">
                    <button className="ghost" onClick={() => duplicateNodes([node.id])} title="Duplicate this node (Ctrl+D)">
                      Duplicate
                    </button>
                    {!confirmDelete ? (
                      <button className="danger" onClick={() => setConfirmDelete(true)} title="Delete this node">
                        Delete
                      </button>
                    ) : (
                      <div className="nem-confirm-delete">
                        <span className="hint">Delete this node?</span>
                        <button className="danger" onClick={() => { deleteNodes([node.id]); handleClose() }}>
                          Confirm
                        </button>
                        <button className="ghost" onClick={() => setConfirmDelete(false)}>
                          Cancel
                        </button>
                      </div>
                    )}
                  </div>
                </>
              ) : (
                <NodeExecutionSettings node={node} meta={meta} setSetting={setSetting} />
              )}
            </div>
          </div>

          {/* OUTPUT panel - execution results */}
          <div
            className={`nem-panel nem-output ${activeTab === 'output' ? 'mobile-active' : ''}`}
            data-panel="output"
            aria-label="Output data"
          >
            <OutputPanel
              data={outputData}
              status={status}
              executing={executing || executionInProgress || traceLoading || nodeStatus === 'running' || nodeStatus === 'queued'}
              error={rawError}
              nodeId={selectedId}
              nodeLabel={node?.settings?.label || node?.name || node?.data?.label || meta?.display_name || node?.type}
              workflowId={workflow?.id}
              executionId={executionId}
              node={node ? { ...node, id: node.id || selectedId } : null}
              onExecuteStep={workflowActive ? undefined : handleExecuteStep}
              onAutoRepair={() => setShowAutoRepair(true)}
              onLoadFullOutput={handleLoadFullOutput}
            />
          </div>
        </div>

        {/* Footer */}
        <footer className="nem-footer">
          {workflow && (
            <span className="nem-version">Version: {workflow.version || '—'}</span>
          )}
          {versions && versions.length > 1 && (
            <span className="nem-versions">
              {versions.slice(0, 3).map((v) => v.version).join(' · ')}
              {versions.length > 3 && ` +${versions.length - 3}`}
            </span>
          )}
          <div className="nem-footer-right">
            <ExpressionHelper workflowId={workflow?.id} nodeId={selectedId} />
          </div>
        </footer>
      </div>
    </div>,
    document.body
  )
}

export default function NodeEditorModal() {
  const nodeEditorOpen = useUiStore((s) => s.nodeEditorOpen)
  const [mounted, setMounted] = useState(false)

  useEffect(() => {
    if (nodeEditorOpen) setMounted(true)
  }, [nodeEditorOpen])

  if (!nodeEditorOpen && !mounted) return null
  return <NodeEditorModalDialog onClosed={() => setMounted(false)} />
}

