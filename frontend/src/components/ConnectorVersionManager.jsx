import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api'
import {
  TERMINAL_UPGRADE_STATUSES as TERMINAL,
  compareSemver,
  formatDate,
  formatDateTime,
  releaseStatusLabel,
  statusTone,
  stepIcon,
} from '../utils/connectorVersioning'
import './ConnectorVersionManager.css'

function newIdempotencyKey() {
  try {
    if (typeof crypto !== 'undefined' && crypto.randomUUID) return crypto.randomUUID()
  } catch {
    // fall through
  }
  return `upg_${Date.now()}_${Math.random().toString(36).slice(2, 10)}`
}

function installationId(connectorKey, workspaceId) {
  return `${workspaceId}::${connectorKey}`
}

function pickSelection(items, preferredConnectorKey, preferredWorkspaceId) {
  if (!Array.isArray(items) || items.length === 0) return null
  if (preferredConnectorKey) {
    const exact = items.find(
      (item) =>
        item.connector_key === preferredConnectorKey &&
        (!preferredWorkspaceId || item.workspace_id === preferredWorkspaceId),
    )
    if (exact) return { connectorKey: exact.connector_key, workspaceId: exact.workspace_id }
    const byKey = items.find((item) => item.connector_key === preferredConnectorKey)
    if (byKey) return { connectorKey: byKey.connector_key, workspaceId: byKey.workspace_id }
  }
  const withUpdate = items.find(
    (item) => item.user_update_available && !item.update_deferred,
  )
  const chosen = withUpdate || items[0]
  return { connectorKey: chosen.connector_key, workspaceId: chosen.workspace_id }
}

export default function ConnectorVersionManager({
  initialConnectorKey = '',
  initialWorkspaceId = '',
  workspaceId = '',
  onUpdateCountChange = null,
}) {
  const [summary, setSummary] = useState({
    items: [],
    workspaces: [],
    update_count: 0,
    workspace_id: workspaceId,
    workspace_name: '',
  })
  const [workspaceFilter, setWorkspaceFilter] = useState(initialWorkspaceId || workspaceId || 'all')
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [selection, setSelection] = useState(() =>
    initialConnectorKey
      ? { connectorKey: initialConnectorKey, workspaceId: initialWorkspaceId || workspaceId || '' }
      : null,
  )
  const [detail, setDetail] = useState(null)
  const [detailLoading, setDetailLoading] = useState(false)
  const [detailError, setDetailError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [actionError, setActionError] = useState(null)
  const [busyAction, setBusyAction] = useState('')
  const [releaseNotes, setReleaseNotes] = useState(null)
  const [dialog, setDialog] = useState(null)
  const [upgrade, setUpgrade] = useState(null)
  const [rollbackOpen, setRollbackOpen] = useState(false)
  const noticeTimerRef = useRef(null)
  const selectionRef = useRef(selection)
  selectionRef.current = selection
  const selectedKey = selection?.connectorKey || ''
  const selectedWorkspaceId = selection?.workspaceId || ''
  const selectedComposite = selection ? installationId(selection.connectorKey, selection.workspaceId) : ''
  const selectedCompositeRef = useRef(selectedComposite)
  selectedCompositeRef.current = selectedComposite

  const showNotice = useCallback((tone, message) => {
    setNotice({ tone, message })
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current)
    if (tone !== 'error') {
      noticeTimerRef.current = setTimeout(() => setNotice(null), 6000)
    }
  }, [])

  useEffect(() => () => {
    if (noticeTimerRef.current) clearTimeout(noticeTimerRef.current)
  }, [])

  const loadSummary = useCallback(async () => {
    const data = await api.listConnectorInstallations(
      workspaceFilter === 'all'
        ? { allWorkspaces: true, compact: true }
        : { workspaceId: workspaceFilter, compact: true },
    )
    const normalized = {
      items: Array.isArray(data?.items) ? data.items : [],
      workspaces: Array.isArray(data?.workspaces) ? data.workspaces : [],
      update_count: Number(data?.update_count || 0),
      workspace_id: workspaceFilter === 'all' ? (data?.workspace_id || '') : workspaceFilter,
      workspace_name: data?.workspace_name || '',
    }
    setSummary(normalized)
    if (typeof onUpdateCountChange === 'function') {
      onUpdateCountChange(normalized.update_count)
    }
    if (typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('connector-versions-changed', {
        detail: { workspaceFilter, summary: normalized },
      }))
    }
    return normalized
  }, [workspaceFilter, onUpdateCountChange])

  const loadDetail = useCallback(async (key, wsId) => {
    if (!key) {
      setDetail(null)
      return null
    }
    const composite = installationId(key, wsId || '')
    setDetailLoading(true)
    setDetailError(null)
    try {
      const data = await api.getConnectorInstallation(key, wsId || '')
      if (selectedCompositeRef.current === composite) {
        setDetail(data)
      }
      return data
    } catch (err) {
      if (selectedCompositeRef.current === composite) {
        setDetail(null)
        setDetailError(err.message || 'Failed to load connector version details.')
      }
      return null
    } finally {
      if (selectedCompositeRef.current === composite) setDetailLoading(false)
    }
  }, [])

  const refreshAll = useCallback(async (preferredSelection = null) => {
    try {
      const normalized = await loadSummary()
      const current = preferredSelection || selectionRef.current
      const exact = current
        ? normalized.items.find(
            (item) =>
              item.connector_key === current.connectorKey &&
              item.workspace_id === current.workspaceId,
          )
        : null
      const target = exact
        ? { connectorKey: exact.connector_key, workspaceId: exact.workspace_id }
        : pickSelection(normalized.items, current?.connectorKey || initialConnectorKey, current?.workspaceId || initialWorkspaceId)
      if (target) {
        setSelection(target)
        await loadDetail(target.connectorKey, target.workspaceId)
      } else {
        setSelection(null)
        setDetail(null)
      }
    } catch (err) {
      setError(err.message || 'Failed to load connector versions.')
    }
  }, [loadDetail, loadSummary, initialConnectorKey, initialWorkspaceId])

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    loadSummary()
      .then((normalized) => {
        if (!active) return
        const current = selectionRef.current
        const stillExists = current
          ? normalized.items.some(
              (item) =>
                item.connector_key === current.connectorKey &&
                item.workspace_id === current.workspaceId,
            )
          : false
        const target = stillExists
          ? current
          : pickSelection(normalized.items, initialConnectorKey, initialWorkspaceId)
        setSelection(target)
        if (!target) setDetail(null)
      })
      .catch((err) => {
        if (active) setError(err.message || 'Failed to load connector versions.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => { active = false }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workspaceFilter])

  useEffect(() => {
    if (initialWorkspaceId) {
      setWorkspaceFilter(initialWorkspaceId)
    }
    if (initialConnectorKey) {
      setSelection((prev) => ({
        connectorKey: initialConnectorKey,
        workspaceId: initialWorkspaceId || prev?.workspaceId || '',
      }))
    }
  }, [initialConnectorKey, initialWorkspaceId])

  useEffect(() => {
    if (!selectedKey) return
    let active = true
    setDetailLoading(true)
    setDetailError(null)
    setUpgrade(null)
    setRollbackOpen(false)
    api.getConnectorInstallation(selectedKey, selectedWorkspaceId)
      .then((data) => {
        if (!active) return
        setDetail(data)
        const activeUpgrade = data?.active_upgrade
        if (activeUpgrade?.id) {
          api.getConnectorUpgrade(activeUpgrade.id)
            .then((u) => { if (active) setUpgrade(u) })
            .catch(() => {})
        }
      })
      .catch((err) => {
        if (!active) return
        setDetail(null)
        setDetailError(err.message || 'Failed to load connector version details.')
      })
      .finally(() => { if (active) setDetailLoading(false) })
    return () => { active = false }
  }, [selectedKey, selectedWorkspaceId])

  // Near-real-time progress polling only while an upgrade is active.
  useEffect(() => {
    if (!upgrade || !upgrade.id || TERMINAL.has(upgrade.status)) return undefined
    let cancelled = false
    let timer = null
    const tick = async () => {
      try {
        const next = await api.getConnectorUpgrade(upgrade.id)
        if (cancelled) return
        setUpgrade(next)
        if (TERMINAL.has(next.status)) {
          if (timer) clearInterval(timer)
          const tone = next.status === 'completed' ? 'success' : 'error'
          const message = next.status === 'completed'
            ? `Upgraded ${next.connector_key} from ${next.from_version} to ${next.to_version}.`
            : next.status === 'rolled_back'
              ? `Upgrade failed post-upgrade verification and was automatically rolled back to ${next.from_version}.`
              : `Upgrade failed: ${next.error?.message || next.error?.code || next.status}.`
          showNotice(tone, message)
          await refreshAll({
            connectorKey: next.connector_key,
            workspaceId: next.workspace_id,
          })
        }
      } catch (err) {
        if (!cancelled) {
          showNotice('error', err.message || 'Could not refresh upgrade progress.')
        }
      }
    }
    tick()
    timer = setInterval(tick, 1500)
    return () => {
      cancelled = true
      if (timer) clearInterval(timer)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [upgrade?.id, upgrade?.status])

  const selectedInstallation = useMemo(
    () =>
      summary.items.find(
        (item) =>
          item.connector_key === selectedKey &&
          (!selectedWorkspaceId || item.workspace_id === selectedWorkspaceId),
      ) || detail,
    [summary.items, selectedKey, selectedWorkspaceId, detail],
  )

  const sortedSummaryItems = useMemo(() => {
    return [...summary.items].sort((a, b) => {
      const aUpdate = a.user_update_available && !a.update_deferred ? 0 : 1
      const bUpdate = b.user_update_available && !b.update_deferred ? 0 : 1
      if (aUpdate !== bUpdate) return aUpdate - bUpdate
      const aLabel = `${a.workspace_name || ''}:${a.connector_key}`
      const bLabel = `${b.workspace_name || ''}:${b.connector_key}`
      return aLabel.localeCompare(bLabel)
    })
  }, [summary.items])

  const refreshPreview = useCallback(async (opts) => {
    const { targetVersion, migrateWorkflows, selectedIds } = opts
    if (!selectedKey) return
    setDialog((prev) => (prev ? { ...prev, loadingPreview: true, error: null } : prev))
    try {
      const preview = await api.previewConnectorUpgrade(
        selectedKey,
        {
          target_version: targetVersion,
          migrate_workflows: Boolean(migrateWorkflows),
          workflow_ids: migrateWorkflows ? selectedIds : undefined,
        },
        selectedWorkspaceId,
      )
      setDialog((prev) => (prev ? {
        ...prev,
        preview,
        loadingPreview: false,
        selectedWorkflowIds: migrateWorkflows
          ? selectedIds
          : (preview.workflow_ids || []),
      } : prev))
    } catch (err) {
      setDialog((prev) => (prev ? {
        ...prev,
        preview: null,
        loadingPreview: false,
        error: err.message || 'Could not assess upgrade impact.',
      } : prev))
    }
  }, [selectedKey, selectedWorkspaceId])

  const openUpgradeDialog = useCallback(async (targetVersion) => {
    const key = selectedKey
    if (!key || !targetVersion) return
    setActionError(null)
    setDialog({
      targetVersion,
      preview: null,
      loadingPreview: true,
      migrateWorkflows: false,
      selectedWorkflowIds: [],
      acknowledge: false,
      submitting: false,
      error: null,
      idempotencyKey: newIdempotencyKey(),
    })
    try {
      const preview = await api.previewConnectorUpgrade(
        key,
        { target_version: targetVersion, migrate_workflows: false },
        selectedWorkspaceId,
      )
      setDialog((prev) => (prev ? {
        ...prev,
        preview,
        loadingPreview: false,
        selectedWorkflowIds: preview.workflow_ids || [],
      } : prev))
    } catch (err) {
      setDialog((prev) => (prev ? {
        ...prev,
        preview: null,
        loadingPreview: false,
        error: err.message || 'Could not assess upgrade impact.',
      } : prev))
    }
  }, [selectedKey, selectedWorkspaceId])

  const toggleMigrateWorkflows = async (checked) => {
    if (!dialog) return
    const preview = dialog.preview
    const allIds = preview?.workflow_ids || []
    const nextIds = checked ? allIds : []
    setDialog((prev) => ({ ...prev, migrateWorkflows: checked, selectedWorkflowIds: nextIds, acknowledge: prev.acknowledge }))
    await refreshPreview({ targetVersion: dialog.targetVersion, migrateWorkflows: checked, selectedIds: nextIds })
  }

  const toggleWorkflowSelection = async (workflowId) => {
    if (!dialog) return
    const current = dialog.selectedWorkflowIds || []
    const nextIds = current.includes(workflowId)
      ? current.filter((id) => id !== workflowId)
      : [...current, workflowId]
    setDialog((prev) => ({ ...prev, selectedWorkflowIds: nextIds }))
    await refreshPreview({ targetVersion: dialog.targetVersion, migrateWorkflows: true, selectedIds: nextIds })
  }

  const submitUpgrade = async () => {
    if (!dialog || !dialog.preview) return
    if (dialog.preview.requires_acknowledgement && !dialog.acknowledge) return
    setDialog((prev) => ({ ...prev, submitting: true, error: null }))
    try {
      const result = await api.startConnectorUpgrade(
        selectedKey,
        {
          target_version: dialog.targetVersion,
          migrate_workflows: Boolean(dialog.migrateWorkflows),
          workflow_ids: dialog.migrateWorkflows ? dialog.selectedWorkflowIds : undefined,
          acknowledge_breaking_changes: Boolean(dialog.acknowledge),
          idempotency_key: dialog.idempotencyKey,
        },
        selectedWorkspaceId,
      )
      setDialog(null)
      setUpgrade(result)
      showNotice('info', `Upgrade to ${dialog.targetVersion} queued. You can keep working while it runs.`)
    } catch (err) {
      setDialog((prev) => (prev ? { ...prev, submitting: false, error: err.message || 'Upgrade request failed.' } : prev))
    }
  }

  const remainOnCurrent = async () => {
    if (!selectedKey || !selectedInstallation) return
    const target = selectedInstallation.latest_active_version || selectedInstallation.latest_version
    if (!target) return
    setBusyAction('remain')
    setActionError(null)
    try {
      await api.remainOnConnectorVersion(selectedKey, {
        target_version: target,
        note: 'Staying on my current connector version.',
      }, selectedWorkspaceId)
      showNotice('info', `Keeping your default for ${selectedKey} on v${selectedInstallation.effective_user_version || selectedInstallation.current_version}. Notifications for v${target} are deferred for your account only.`)
      await refreshAll({ connectorKey: selectedKey, workspaceId: selectedWorkspaceId })
    } catch (err) {
      setActionError(err.message || 'Could not save your version preference.')
    } finally {
      setBusyAction('')
    }
  }

  const updateMyDefault = async (version) => {
    if (!selectedKey) return
    setBusyAction('preference')
    setActionError(null)
    try {
      await api.setConnectorPreference(
        selectedKey,
        { version: version || null },
        selectedWorkspaceId,
      )
      showNotice(
        'success',
        version
          ? `Your new workflows will use ${selectedKey} v${version}.`
          : `Your new workflows now follow the workspace default for ${selectedKey}.`,
      )
      await refreshAll({ connectorKey: selectedKey, workspaceId: selectedWorkspaceId })
    } catch (err) {
      setActionError(err.message || 'Could not save your version preference.')
    } finally {
      setBusyAction('')
    }
  }

  const useLatestForMyWorkflows = async () => {
    if (!selectedInstallation) return
    const latest = selectedInstallation.latest_active_version || selectedInstallation.latest_version
    if (!latest) return
    await updateMyDefault(latest)
  }

  const confirmRollback = async () => {
    if (!selectedKey || !detail) return
    setBusyAction('rollback')
    setActionError(null)
    try {
      const target = detail.previous_version || detail.latest_rollback?.from_version
      const result = await api.rollbackConnectorInstallation(
        selectedKey,
        { target_version: target || undefined, restore_snapshot: true },
        selectedWorkspaceId,
      )
      setRollbackOpen(false)
      showNotice('success', `Rolled back ${selectedKey} to ${result.rollback.to_version}.`)
      await refreshAll({ connectorKey: selectedKey, workspaceId: selectedWorkspaceId })
    } catch (err) {
      setActionError(err.message || 'Rollback failed.')
      setRollbackOpen(false)
    } finally {
      setBusyAction('')
    }
  }

  const retryUpgrade = async () => {
    if (!upgrade) return
    setBusyAction('retry')
    setActionError(null)
    try {
      const next = await api.retryConnectorUpgrade(upgrade.id)
      setUpgrade(next)
      showNotice('info', 'Upgrade retry queued.')
    } catch (err) {
      setActionError(err.message || 'Could not retry the upgrade.')
    } finally {
      setBusyAction('')
    }
  }

  const cancelUpgrade = async () => {
    if (!upgrade) return
    setBusyAction('cancel')
    setActionError(null)
    try {
      const next = await api.cancelConnectorUpgrade(upgrade.id)
      setUpgrade(next)
      showNotice('info', 'Queued upgrade cancelled.')
      await refreshAll({ connectorKey: selectedKey, workspaceId: selectedWorkspaceId })
    } catch (err) {
      setActionError(err.message || 'Could not cancel the upgrade.')
    } finally {
      setBusyAction('')
    }
  }

  useEffect(() => {
    const onKeyDown = (event) => {
      if (event.key !== 'Escape') return
      if (dialog && !dialog.submitting) setDialog(null)
      else if (releaseNotes) setReleaseNotes(null)
      else if (rollbackOpen) setRollbackOpen(false)
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [dialog, releaseNotes, rollbackOpen])

  const currentRelease = detail?.current_release
  const latestRelease = detail?.latest_release
  const preview = dialog?.preview
  const upgradeActive = upgrade && !TERMINAL.has(upgrade.status)
  const releasePanel = detail?.update_available ? latestRelease : currentRelease
  const canRollback = Boolean(detail?.can_edit && detail?.previous_version) && !upgradeActive && !busyAction
  const workspaceNameById = useMemo(() => {
    const map = {}
    for (const ws of summary.workspaces || []) map[ws.id] = ws.name
    return map
  }, [summary.workspaces])
  const detailWorkspaceName =
    detail?.workspace_name || workspaceNameById[selectedWorkspaceId] || summary.workspace_name || ''

  if (loading) {
    return (
      <div className="cvm-root" role="status" aria-live="polite">
        <div className="cvm-loading">Loading connector versions…</div>
      </div>
    )
  }

  if (error) {
    return (
      <div className="cvm-root">
        <div className="cvm-alert cvm-alert--error" role="alert">
          <strong>Could not load connector versions.</strong> {error}
          <button type="button" className="ghost" onClick={() => refreshAll(null)}>Retry</button>
        </div>
      </div>
    )
  }

  return (
    <div className="cvm-root">
      {notice && (
        <div className={`cvm-notice cvm-notice--${notice.tone}`} role={notice.tone === 'error' ? 'alert' : 'status'} aria-live="polite">
          <span>{notice.message}</span>
          <button type="button" className="cvm-icon-btn" aria-label="Dismiss notification" onClick={() => setNotice(null)}>×</button>
        </div>
      )}
      {actionError && (
        <div className="cvm-alert cvm-alert--error" role="alert">
          <span>{actionError}</span>
          <button type="button" className="cvm-icon-btn" aria-label="Dismiss error" onClick={() => setActionError(null)}>×</button>
        </div>
      )}

      <div className="cvm-layout">
        <aside className="cvm-sidebar" aria-label="Installed connectors">
          <div className="cvm-sidebar-header">
            <div>
              <h3>Installed connectors</h3>
              <p className="cvm-muted">
                {summary.items.length} installation{summary.items.length === 1 ? '' : 's'}
                {workspaceFilter === 'all' ? ' across your workspaces' : ` in ${summary.workspace_name || 'this workspace'}`}
              </p>
            </div>
            {summary.update_count > 0 && (
              <span className="cvm-badge cvm-badge--update">{summary.update_count} update{summary.update_count === 1 ? '' : 's'}</span>
            )}
          </div>
          {(summary.workspaces?.length || 0) > 1 && (
            <label className="cvm-workspace-filter">
              <span>Workspace</span>
              <select
                aria-label="Filter connector installations by workspace"
                value={workspaceFilter}
                onChange={(event) => {
                  setWorkspaceFilter(event.target.value)
                  setSelection(null)
                  setDetail(null)
                  setActionError(null)
                  setNotice(null)
                }}
              >
                <option value="all">All my workspaces ({summary.workspaces.length})</option>
                {summary.workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id}>
                    {ws.name}{ws.can_edit ? '' : ' (view only)'}
                  </option>
                ))}
              </select>
            </label>
          )}
          {summary.items.length === 0 ? (
            <div className="cvm-empty">
              <p>No connectors are installed{workspaceFilter === 'all' ? ' in your workspaces' : ' in this workspace'} yet.</p>
              <p className="cvm-muted">Add a connector node to a workflow to install its current release, then return here to manage versions.</p>
            </div>
          ) : (
            <ul className="cvm-list">
              {sortedSummaryItems.map((item) => {
                const active =
                  item.connector_key === selectedKey &&
                  (!selectedWorkspaceId || item.workspace_id === selectedWorkspaceId)
                const showWorkspace = workspaceFilter === 'all' || (summary.workspaces?.length || 0) > 1
                return (
                  <li key={`${item.workspace_id}:${item.connector_key}`}>
                    <button
                      type="button"
                      className={`cvm-list-item ${active ? 'is-selected' : ''}`}
                      onClick={() => {
                        setSelection({ connectorKey: item.connector_key, workspaceId: item.workspace_id })
                        setActionError(null)
                        setNotice(null)
                      }}
                      aria-pressed={active}
                    >
                      <span className="cvm-list-title">
                        {item.connector_key.replaceAll('_', ' ')}
                        {showWorkspace && (
                          <span className="cvm-workspace-chip">{item.workspace_name || 'Workspace'}</span>
                        )}
                      </span>
                      <span className="cvm-list-meta">
                        <span>v{item.current_version}</span>
                        {item.user_preferred_version && (
                          <span className="cvm-badge cvm-badge--info">My default v{item.effective_user_version}</span>
                        )}
                        {item.user_update_available && !item.update_deferred && (
                          <span className="cvm-badge cvm-badge--update">
                            Update v{item.latest_active_version || item.latest_version}
                          </span>
                        )}
                        {item.update_deferred && <span className="cvm-badge cvm-badge--neutral">Deferred</span>}
                        {item.deprecated && <span className="cvm-badge cvm-badge--warning">Deprecated</span>}
                        {item.end_of_life && <span className="cvm-badge cvm-badge--danger">EOL</span>}
                        {item.active_upgrade && <span className="cvm-badge cvm-badge--info">Upgrading…</span>}
                      </span>
                    </button>
                  </li>
                )
              })}
            </ul>
          )}
        </aside>

        <section className="cvm-detail" aria-live="polite">
          {!selectedKey && summary.items.length > 0 && (
            <div className="cvm-empty">Select an installed connector to review versions and updates.</div>
          )}
          {selectedKey && detailLoading && !detail && (
            <div className="cvm-loading">Loading {selectedKey.replaceAll('_', ' ')} versions…</div>
          )}
          {detailError && (
            <div className="cvm-alert cvm-alert--error" role="alert">
              {detailError}
              <button
                type="button"
                className="ghost"
                onClick={() => loadDetail(selectedKey, selectedWorkspaceId)}
              >
                Retry
              </button>
            </div>
          )}
          {selectedKey && detail && (
            <>
              <div className="cvm-detail-header">
                <div>
                  <h2>
                    {selectedKey.replaceAll('_', ' ')}
                    {detailWorkspaceName && (
                      <span className="cvm-detail-workspace">{detailWorkspaceName}</span>
                    )}
                  </h2>
                  <div className="cvm-version-row">
                    <span className="cvm-version-chip" title="Workspace installed version">
                      Installed v{detail.current_version}
                    </span>
                    <span className="cvm-muted" aria-hidden="true">→</span>
                    <span className={`cvm-version-chip ${detail.update_available || detail.user_update_available ? 'is-latest' : ''}`} title="Latest published version">
                      Latest v{detail.latest_active_version || detail.latest_version}
                    </span>
                    {detail.user_preferred_version && (
                      <span className="cvm-badge cvm-badge--info">
                        My default v{detail.effective_user_version}
                      </span>
                    )}
                    {detail.user_update_available && !detail.update_deferred && (
                      <span className="cvm-badge cvm-badge--update" role="status">Update available</span>
                    )}
                    {!detail.user_update_available && detail.update_available && (
                      <span className="cvm-badge cvm-badge--update" role="status">
                        Workspace update available
                      </span>
                    )}
                    {detail.update_deferred && (
                      <span className="cvm-badge cvm-badge--neutral">
                        Staying on v{detail.effective_user_version}
                      </span>
                    )}
                    {detail.current_release && (
                      <span className={`cvm-badge cvm-badge--${statusTone(detail.current_release)}`}>
                        {releaseStatusLabel(detail.current_release)}
                      </span>
                    )}
                    {!detail.can_edit && (
                      <span className="cvm-badge cvm-badge--neutral">View only workspace</span>
                    )}
                  </div>
                </div>
                <div className="cvm-header-actions">
                  {detail.can_edit && detail.update_available && !upgradeActive && (
                    <>
                      <button
                        type="button"
                        className="primary"
                        onClick={() => openUpgradeDialog(detail.latest_active_version || detail.latest_version)}
                      >
                        Update now
                      </button>
                      <button
                        type="button"
                        className="ghost"
                        onClick={remainOnCurrent}
                        disabled={busyAction === 'remain'}
                      >
                        {busyAction === 'remain' ? 'Saving…' : 'Remain on current version'}
                      </button>
                    </>
                  )}
                  {!detail.can_edit && detail.user_update_available && !upgradeActive && (
                    <>
                      <button
                        type="button"
                        className="primary"
                        onClick={useLatestForMyWorkflows}
                        disabled={busyAction === 'preference'}
                      >
                        {busyAction === 'preference'
                          ? 'Saving…'
                          : `Use v${detail.latest_active_version || detail.latest_version} for my new workflows`}
                      </button>
                      <button
                        type="button"
                        className="ghost"
                        onClick={remainOnCurrent}
                        disabled={busyAction === 'remain'}
                      >
                        {busyAction === 'remain' ? 'Saving…' : 'Remain on current version'}
                      </button>
                    </>
                  )}
                  {canRollback && (
                    <button type="button" className="ghost" onClick={() => setRollbackOpen(true)}>
                      Roll back…
                    </button>
                  )}
                </div>
              </div>

              <div className="cvm-pref-row" aria-label="My connector version preference">
                <div>
                  <strong>My default for new workflows</strong>
                  <p className="cvm-muted">
                    Effective: v{detail.effective_user_version}
                    {detail.following_workspace_default
                      ? ' (following the workspace installation)'
                      : ' (personal preference)'}.
                    This choice only affects new workflow nodes you create and never changes other members or existing workflow pins.
                  </p>
                </div>
                <label className="cvm-pref-control">
                  <span className="sr-only">My default version</span>
                  <select
                    aria-label={`My default version for ${selectedKey.replaceAll('_', ' ')}`}
                    value={detail.user_preferred_version || ''}
                    disabled={busyAction === 'preference'}
                    onChange={(event) => updateMyDefault(event.target.value)}
                  >
                    <option value="">
                      Follow workspace default (v{detail.current_version})
                    </option>
                    {(detail.releases || [])
                      .filter((release) => !release.is_yanked)
                      .map((release) => (
                        <option key={release.version} value={release.version}>
                          v{release.version} — {releaseStatusLabel(release)}
                        </option>
                      ))}
                  </select>
                </label>
              </div>

              {(detail.deprecated || detail.end_of_life) && (
                <div className={`cvm-alert ${detail.end_of_life ? 'cvm-alert--error' : 'cvm-alert--warning'}`} role="status">
                  <strong>{detail.end_of_life ? 'End-of-life version.' : 'Deprecated version.'}</strong>{' '}
                  {detail.deprecation_message || 'This connector version is no longer actively supported. Review the latest release and plan an upgrade.'}
                </div>
              )}

              {upgrade && (
                <section className={`cvm-progress-card ${upgradeActive ? 'is-active' : `is-${upgrade.status}`}`} aria-label="Upgrade progress">
                  <div className="cvm-progress-head">
                    <div>
                      <h3>
                        Upgrade {upgrade.connector_key} v{upgrade.from_version} → v{upgrade.to_version}
                      </h3>
                      <p className="cvm-muted">
                        {upgradeActive
                          ? `In progress — step ${upgrade.current_step || 'queued'} (${upgrade.progress || 0}%)`
                          : upgrade.status === 'completed'
                            ? `Completed ${formatDateTime(upgrade.completed_at)}`
                            : upgrade.status === 'rolled_back'
                              ? 'Upgrade failed and was rolled back automatically.'
                              : `Status: ${upgrade.status}`}
                      </p>
                    </div>
                    <div className="cvm-progress-actions">
                      {upgrade.can_cancel && (
                        <button type="button" className="ghost" onClick={cancelUpgrade} disabled={busyAction === 'cancel'}>
                          Cancel
                        </button>
                      )}
                      {upgrade.can_retry && (
                        <button type="button" className="primary" onClick={retryUpgrade} disabled={busyAction === 'retry'}>
                          {busyAction === 'retry' ? 'Retrying…' : 'Retry upgrade'}
                        </button>
                      )}
                    </div>
                  </div>
                  <div
                    className="cvm-progress-bar"
                    role="progressbar"
                    aria-valuemin={0}
                    aria-valuemax={100}
                    aria-valuenow={Number(upgrade.progress || 0)}
                    aria-label="Upgrade progress"
                  >
                    <div className="cvm-progress-fill" style={{ width: `${Number(upgrade.progress || 0)}%` }} />
                  </div>
                  {Array.isArray(upgrade.steps) && (
                    <ol className="cvm-steps">
                      {upgrade.steps.map((step, index) => (
                        <li key={step.key || index} className={`cvm-step is-${step.status}`}>
                          <span className="cvm-step-icon" aria-hidden="true">{stepIcon(step.status)}</span>
                          <span className="cvm-step-label">{step.label || step.key}</span>
                          <span className="cvm-step-status">{step.status}</span>
                        </li>
                      ))}
                    </ol>
                  )}
                  {upgrade.error && (
                    <div className="cvm-alert cvm-alert--error" role="alert">
                      <strong>{upgrade.error.code || 'Upgrade failed'}:</strong> {upgrade.error.message}
                      {upgrade.error.details && Object.keys(upgrade.error.details).length > 0 && (
                        <details>
                          <summary>Diagnostics</summary>
                          <pre className="cvm-pre">{JSON.stringify(upgrade.error.details, null, 2)}</pre>
                        </details>
                      )}
                    </div>
                  )}
                  {upgrade.diagnostics && (
                    <details className="cvm-details">
                      <summary>Execution diagnostics</summary>
                      <pre className="cvm-pre">{JSON.stringify(upgrade.diagnostics, null, 2)}</pre>
                    </details>
                  )}
                </section>
              )}

              {releasePanel && (
                <section className="cvm-card" aria-label={detail.update_available ? 'Latest release' : 'Current release'}>
                  <div className="cvm-card-head">
                    <div>
                      <h3>{detail.update_available ? `Available update: v${releasePanel.version}` : `Installed release: v${releasePanel.version}`}</h3>
                      <p className="cvm-muted">
                        Released {formatDate(releasePanel.release_date)} · {releasePanel.implementation}
                        {releasePanel.is_signed ? ` · signed (${releasePanel.signing_key_id})` : ''}
                      </p>
                    </div>
                    <button type="button" className="ghost" onClick={() => setReleaseNotes(releasePanel)}>
                      Release notes
                    </button>
                  </div>
                  {releasePanel.summary && <p className="cvm-summary">{releasePanel.summary}</p>}
                  {releasePanel.changelog && <p className="cvm-changelog">{releasePanel.changelog}</p>}
                  <ReleaseHighlights release={releasePanel} />
                </section>
              )}

              <section className="cvm-card" aria-label="Version history">
                <div className="cvm-card-head">
                  <div>
                    <h3>Version history</h3>
                    <p className="cvm-muted">{detail.releases?.length || 0} published release{detail.releases?.length === 1 ? '' : 's'}</p>
                  </div>
                </div>
                {Array.isArray(detail.releases) && detail.releases.length > 0 ? (
                  <ul className="cvm-release-list">
                    {detail.releases.map((release) => {
                      const isInstalled = release.version === detail.current_version
                      const isNewer = release.status === 'active' && !isInstalled &&
                        compareSemver(release.version, detail.current_version) > 0
                      return (
                        <li key={release.version} className="cvm-release-row">
                          <div className="cvm-release-main">
                            <div className="cvm-release-title">
                              <strong>v{release.version}</strong>
                              {isInstalled && <span className="cvm-badge cvm-badge--success">Installed</span>}
                              <span className={`cvm-badge cvm-badge--${statusTone(release)}`}>{releaseStatusLabel(release)}</span>
                              {release.is_signed && <span className="cvm-badge cvm-badge--neutral">Signed</span>}
                            </div>
                            <div className="cvm-muted">
                              {formatDate(release.release_date)}
                              {release.summary ? ` · ${release.summary}` : ''}
                            </div>
                          </div>
                          <div className="cvm-release-actions">
                            <button type="button" className="ghost" onClick={() => setReleaseNotes(release)}>
                              Notes
                            </button>
                            {isNewer && !upgradeActive && (
                              <button type="button" className="ghost" onClick={() => openUpgradeDialog(release.version)}>
                                Upgrade to v{release.version}
                              </button>
                            )}
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                ) : (
                  <p className="cvm-muted">No release history recorded yet.</p>
                )}
              </section>

              <div className="cvm-grid-2">
                <section className="cvm-card" aria-label="Workflows using this connector">
                  <h3>Workflows using this connector</h3>
                  {Array.isArray(detail.workflows) && detail.workflows.length > 0 ? (
                    <ul className="cvm-compact-list">
                      {detail.workflows.map((workflow) => (
                        <li key={workflow.id}>
                          <span>{workflow.name || workflow.id}</span>
                          <code>{workflow.id}</code>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="cvm-muted">No workflow nodes currently reference this connector.</p>
                  )}
                  <p className="cvm-hint">
                    Existing workflow nodes stay pinned to their explicit connector version until you choose to migrate them.
                  </p>
                </section>

                <section className="cvm-card" aria-label="Upgrade and rollback history">
                  <h3>Migration &amp; rollback history</h3>
                  {Array.isArray(detail.migrations) && detail.migrations.length > 0 ? (
                    <ul className="cvm-history-list">
                      {detail.migrations.slice(0, 5).map((migration) => (
                        <li key={migration.id}>
                          <div>
                            <strong>v{migration.from_version} → v{migration.to_version}</strong>
                            <span className="cvm-muted"> · {formatDateTime(migration.created_at)}</span>
                          </div>
                          {migration.irreversible_actions?.length > 0 && (
                            <div className="cvm-alert cvm-alert--warning cvm-alert--compact">
                              Irreversible actions: {migration.irreversible_actions.map((item) => item.id).join(', ')}
                            </div>
                          )}
                          {migration.external_side_effects?.length > 0 && (
                            <div className="cvm-alert cvm-alert--warning cvm-alert--compact">
                              External side effects: {migration.external_side_effects.map((item) => item.id).join(', ')}
                            </div>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="cvm-muted">No migrations executed yet.</p>
                  )}
                  {Array.isArray(detail.rollbacks) && detail.rollbacks.length > 0 && (
                    <ul className="cvm-history-list">
                      {detail.rollbacks.slice(0, 5).map((rollback) => (
                        <li key={rollback.id}>
                          <div>
                            <strong>
                              Rollback v{rollback.from_version} → v{rollback.to_version}
                            </strong>
                            <span className="cvm-muted">
                              {' '}· {rollback.automatic ? 'Automatic' : 'Manual'} · {formatDateTime(rollback.created_at)}
                            </span>
                          </div>
                          {rollback.restored_configuration && (
                            <div className="cvm-muted">Configuration and workflow snapshot restored.</div>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </section>
              </div>
            </>
          )}
        </section>
      </div>

      {releaseNotes && (
        <div className="cvm-modal-overlay" onClick={() => setReleaseNotes(null)}>
          <div
            className="cvm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="cvm-release-notes-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="cvm-modal-head">
              <div>
                <h2 id="cvm-release-notes-title">
                  {selectedKey.replaceAll('_', ' ')} v{releaseNotes.version} release notes
                </h2>
                <p className="cvm-muted">
                  Released {formatDate(releaseNotes.release_date)} · {releaseStatusLabel(releaseNotes)}
                </p>
              </div>
              <button type="button" className="cvm-icon-btn" aria-label="Close release notes" onClick={() => setReleaseNotes(null)}>×</button>
            </div>
            <ReleaseNotesBody release={releaseNotes} />
          </div>
        </div>
      )}

      {dialog && (
        <div className="cvm-modal-overlay" onClick={() => { if (!dialog.submitting) setDialog(null) }}>
          <div
            className="cvm-modal cvm-modal--wide"
            role="dialog"
            aria-modal="true"
            aria-labelledby="cvm-upgrade-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="cvm-modal-head">
              <div>
                <h2 id="cvm-upgrade-title">
                  Upgrade {selectedKey.replaceAll('_', ' ')} to v{dialog.targetVersion}
                </h2>
                <p className="cvm-muted">
                  Installed v{detail?.current_version}. The current version stays active until the new version is validated.
                </p>
              </div>
              <button
                type="button"
                className="cvm-icon-btn"
                aria-label="Close upgrade dialog"
                disabled={dialog.submitting}
                onClick={() => setDialog(null)}
              >×</button>
            </div>

            {dialog.loadingPreview && !preview && (
              <div className="cvm-loading" role="status">Assessing upgrade impact…</div>
            )}
            {dialog.error && (
              <div className="cvm-alert cvm-alert--error" role="alert">{dialog.error}</div>
            )}
            {preview && (
              <div className="cvm-dialog-body">
                <div className="cvm-impact-summary">
                  <div><span className="cvm-kpi">{preview.from_version} → {preview.to_version}</span><span className="cvm-kpi-label">Version change</span></div>
                  <div><span className="cvm-kpi">{preview.summary?.affected_workflow_count ?? 0}</span><span className="cvm-kpi-label">Workflows using installer</span></div>
                  <div><span className="cvm-kpi">{preview.summary?.blocked_workflow_count ?? 0}</span><span className="cvm-kpi-label">Incompatible workflows</span></div>
                  <div><span className="cvm-kpi">{preview.summary?.breaking_change_count ?? 0}</span><span className="cvm-kpi-label">Breaking changes</span></div>
                </div>

                {preview.target_release?.summary && (
                  <p className="cvm-summary">{preview.target_release.summary}</p>
                )}
                <ReleaseHighlights release={preview.target_release} compact />

                {(preview.declared_breaking_changes?.length > 0 || preview.detected_breaking_changes?.length > 0) && (
                  <div className="cvm-alert cvm-alert--warning" role="note">
                    <strong>Breaking changes need explicit review.</strong>
                    <ul className="cvm-bullet-list">
                      {preview.declared_breaking_changes?.map((item, index) => (
                        <li key={`declared-${index}`}>
                          {typeof item === 'string' ? item : `${item.title || 'Breaking change'}${item.description ? ` — ${item.description}` : ''}`}
                        </li>
                      ))}
                      {preview.detected_breaking_changes?.map((item, index) => (
                        <li key={`detected-${index}`}>{item}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {preview.irreversible_actions?.length > 0 && (
                  <div className="cvm-alert cvm-alert--warning" role="note">
                    <strong>Irreversible migrations:</strong>{' '}
                    {preview.irreversible_actions.map((item) => item.id || item.description).join(', ')}.
                    These cannot be undone by a version rollback.
                  </div>
                )}
                {preview.external_side_effects?.length > 0 && (
                  <div className="cvm-alert cvm-alert--warning" role="note">
                    <strong>External side effects:</strong>{' '}
                    {preview.external_side_effects.map((item) => item.id || item.description).join(', ')}.
                    These may persist outside Flowsmith if you roll back.
                  </div>
                )}

                <div className="cvm-section">
                  <h3>Workflow impact</h3>
                  {Array.isArray(preview.workflow_impacts) && preview.workflow_impacts.length > 0 ? (
                    <ul className="cvm-impact-list">
                      {preview.workflow_impacts.map((wf) => {
                        const blocked = wf.status === 'blocked'
                        const selected = (dialog.selectedWorkflowIds || []).includes(wf.workflow_id)
                        return (
                          <li key={wf.workflow_id} className={`cvm-impact-item ${blocked ? 'is-blocked' : ''}`}>
                            <label className="cvm-checkbox-row">
                              <input
                                type="checkbox"
                                checked={dialog.migrateWorkflows ? selected : false}
                                disabled={!dialog.migrateWorkflows || blocked || dialog.loadingPreview || dialog.submitting}
                                onChange={() => toggleWorkflowSelection(wf.workflow_id)}
                              />
                              <span>
                                <strong>{wf.workflow_name || wf.workflow_id}</strong>
                                {wf.active && <span className="cvm-badge cvm-badge--success">Active</span>}
                                <span className={`cvm-badge cvm-badge--${blocked ? 'danger' : wf.status === 'migratable' ? 'info' : 'neutral'}`}>
                                  {blocked ? 'Blocked' : wf.status === 'migratable' ? 'Can be migrated' : 'Compatible'}
                                </span>
                              </span>
                            </label>
                            {Array.isArray(wf.node_impacts) && wf.node_impacts.length > 0 && (
                              <ul className="cvm-node-impact-list">
                                {wf.node_impacts.map((node) => (
                                  <li key={node.node_id}>
                                    <code>{node.node_type}</code> node <code>{node.node_id}</code>: v{node.from_version} → v{node.to_version}
                                    {node.operation ? ` · operation ${node.operation}` : ''}
                                    {node.issues?.map((issue, index) => (
                                      <div key={index} className={`cvm-issue cvm-issue--${issue.severity}`}>
                                        {issue.message}
                                      </div>
                                    ))}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </li>
                        )
                      })}
                    </ul>
                  ) : (
                    <p className="cvm-muted">No workflows are pinned to older versions of this connector.</p>
                  )}
                  <label className="cvm-checkbox-row cvm-migrate-toggle">
                    <input
                      type="checkbox"
                      checked={dialog.migrateWorkflows}
                      disabled={dialog.loadingPreview || dialog.submitting}
                      onChange={(event) => toggleMigrateWorkflows(event.target.checked)}
                    />
                    <span>
                      <strong>Also migrate selected workflows to v{dialog.targetVersion}</strong>
                      <span className="cvm-muted"> If left unchecked, only the connector installation version changes; every workflow keeps its current pin.</span>
                    </span>
                  </label>
                  {dialog.loadingPreview && <div className="cvm-muted" role="status">Re-assessing workflow compatibility…</div>}
                  {dialog.migrateWorkflows && !preview.migratable && (
                    <div className="cvm-alert cvm-alert--error cvm-alert--compact" role="alert">
                      The selected workflows cannot be migrated safely. Uncheck incompatible workflows or review their issues above.
                    </div>
                  )}
                  {dialog.migrateWorkflows && preview.credential_blocking && (
                    <div className="cvm-alert cvm-alert--error cvm-alert--compact" role="alert">
                      One or more referenced credentials failed validation for the target version.
                    </div>
                  )}
                </div>

                {Array.isArray(preview.credential_checks) && preview.credential_checks.length > 0 && (
                  <div className="cvm-section">
                    <h3>Credential validation</h3>
                    <ul className="cvm-compact-list">
                      {preview.credential_checks.map((check) => (
                        <li key={check.credential_id}>
                          <span><code>{check.credential_id}</code> {check.type ? `(${check.type})` : ''}</span>
                          <span className={`cvm-badge cvm-badge--${check.status === 'ok' ? 'success' : 'danger'}`}>{check.status}</span>
                        </li>
                      ))}
                    </ul>
                    <p className="cvm-hint">Credential records are validated without decrypting or exposing secret values.</p>
                  </div>
                )}

                {preview.requires_acknowledgement && (
                  <label className="cvm-checkbox-row cvm-ack-row">
                    <input
                      type="checkbox"
                      checked={dialog.acknowledge}
                      disabled={dialog.submitting}
                      onChange={(event) => setDialog((prev) => ({ ...prev, acknowledge: event.target.checked }))}
                    />
                    <span>
                      I have reviewed the breaking changes and compatibility impact and want to proceed.
                    </span>
                  </label>
                )}

                {dialog.error && (
                  <div className="cvm-alert cvm-alert--error" role="alert">{dialog.error}</div>
                )}

                <div className="cvm-modal-footer">
                  <button type="button" className="ghost" onClick={() => setDialog(null)} disabled={dialog.submitting}>
                    Cancel
                  </button>
                  <button
                    type="button"
                    className="primary"
                    onClick={submitUpgrade}
                    disabled={
                      dialog.submitting
                      || dialog.loadingPreview
                      || !preview
                      || (preview.requires_acknowledgement && !dialog.acknowledge)
                      || (dialog.migrateWorkflows && !preview.migratable)
                    }
                  >
                    {dialog.submitting ? 'Queueing upgrade…' : `Confirm upgrade to v${dialog.targetVersion}`}
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {rollbackOpen && detail && (
        <div className="cvm-modal-overlay" onClick={() => { if (busyAction !== 'rollback') setRollbackOpen(false) }}>
          <div
            className="cvm-modal"
            role="dialog"
            aria-modal="true"
            aria-labelledby="cvm-rollback-title"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="cvm-modal-head">
              <div>
                <h2 id="cvm-rollback-title">Roll back {selectedKey.replaceAll('_', ' ')}</h2>
                <p className="cvm-muted">
                  Restore v{detail.previous_version || detail.latest_rollback?.from_version || 'previous'} and its workflow configuration snapshot.
                </p>
              </div>
              <button type="button" className="cvm-icon-btn" aria-label="Close rollback dialog" disabled={busyAction === 'rollback'} onClick={() => setRollbackOpen(false)}>×</button>
            </div>
            <div className="cvm-dialog-body">
              <p>
                The current active version stays operational until the atomic rollback succeeds.
                Workflows migrated by the last upgrade are restored to their previous connector pins and configuration.
              </p>
              <div className="cvm-alert cvm-alert--warning cvm-alert--compact">
                Irreversible migrations and external side effects recorded during the upgrade are not undone by a version rollback.
              </div>
              <div className="cvm-modal-footer">
                <button type="button" className="ghost" onClick={() => setRollbackOpen(false)} disabled={busyAction === 'rollback'}>
                  Cancel
                </button>
                <button type="button" className="primary" onClick={confirmRollback} disabled={busyAction === 'rollback'}>
                  {busyAction === 'rollback' ? 'Rolling back…' : 'Confirm rollback'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}

function ReleaseHighlights({ release, compact = false }) {
  if (!release) return null
  const features = release.features || []
  const bugFixes = release.bug_fixes || []
  const security = release.security_fixes || []
  const breaking = release.breaking_changes || []
  const compatibility = release.compatibility || {}
  const deprecation = release.deprecation || {}
  if (!features.length && !bugFixes.length && !security.length && !breaking.length && !Object.keys(compatibility).length && !deprecation.message) {
    return null
  }
  return (
    <div className={`cvm-highlights ${compact ? 'is-compact' : ''}`}>
      {features.length > 0 && (
        <div><h4>New features</h4><ul>{features.map((item, index) => <li key={index}>{typeof item === 'string' ? item : JSON.stringify(item)}</li>)}</ul></div>
      )}
      {bugFixes.length > 0 && (
        <div><h4>Bug fixes</h4><ul>{bugFixes.map((item, index) => <li key={index}>{typeof item === 'string' ? item : JSON.stringify(item)}</li>)}</ul></div>
      )}
      {security.length > 0 && (
        <div><h4>Security improvements</h4><ul>{security.map((item, index) => <li key={index}>{typeof item === 'string' ? item : JSON.stringify(item)}</li>)}</ul></div>
      )}
      {breaking.length > 0 && (
        <div><h4>Breaking changes</h4><ul>{breaking.map((item, index) => <li key={index}>{typeof item === 'string' ? item : `${item.title || 'Breaking change'}${item.description ? ` — ${item.description}` : ''}`}</li>)}</ul></div>
      )}
      {(compatibility.backward_compatible === false || compatibility.notes || deprecation.message) && (
        <div>
          <h4>Compatibility</h4>
          <ul>
            {compatibility.backward_compatible === false && <li>Not backward compatible — explicit review required.</li>}
            {compatibility.minimum_platform_version && <li>Minimum platform version {compatibility.minimum_platform_version}.</li>}
            {compatibility.notes && <li>{compatibility.notes}</li>}
            {deprecation.message && <li>{deprecation.message}</li>}
          </ul>
        </div>
      )}
    </div>
  )
}

function ReleaseNotesBody({ release }) {
  return (
    <div className="cvm-dialog-body">
      {release.summary && <p className="cvm-summary">{release.summary}</p>}
      {release.changelog && (
        <div className="cvm-section">
          <h3>Changelog</h3>
          <p>{release.changelog}</p>
        </div>
      )}
      <ReleaseHighlights release={release} />
      {release.breaking_changes?.length > 0 && (
        <div className="cvm-alert cvm-alert--warning">
          This release contains breaking changes. Existing workflows remain on their pinned versions until you explicitly migrate them.
        </div>
      )}
      {release.migrations?.length > 0 && (
        <div className="cvm-section">
          <h3>Migration rules</h3>
          <ul className="cvm-bullet-list">
            {release.migrations.map((migration) => (
              <li key={migration.id}>
                <code>{migration.id}</code> — {migration.description || 'Configuration migration'}
                {migration.reversible === false ? ' · irreversible' : ''}
                {migration.external_side_effects ? ' · external side effects' : ''}
              </li>
            ))}
          </ul>
        </div>
      )}
      <div className="cvm-section cvm-release-meta">
        <h3>Release integrity</h3>
        <dl>
          <div><dt>Release date</dt><dd>{formatDateTime(release.release_date)}</dd></div>
          <div><dt>Status</dt><dd>{releaseStatusLabel(release)}</dd></div>
          <div><dt>Implementation</dt><dd>{release.implementation}</dd></div>
          <div><dt>Content digest</dt><dd><code>{release.content_sha256}</code></dd></div>
          <div><dt>Signature</dt><dd>{release.is_signed ? `Signed (${release.signing_key_id})` : 'Unsigned'}</dd></div>
        </dl>
      </div>
      {release.deprecation?.policy && Object.keys(release.deprecation.policy).length > 0 && (
        <div className="cvm-alert cvm-alert--warning">
          Deprecation policy: {JSON.stringify(release.deprecation.policy)}
        </div>
      )}
    </div>
  )
}
