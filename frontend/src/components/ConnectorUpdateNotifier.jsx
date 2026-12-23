import { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api'
import { formatUpdateRange, groupConnectorUpdates } from '../utils/connectorVersioning'
import './ConnectorUpdateNotifier.css'

const DISMISS_KEY = 'flowsmith_connector_updates_dismissed'

export default function ConnectorUpdateNotifier() {
  const navigate = useNavigate()
  const location = useLocation()
  const [items, setItems] = useState([])
  const [dismissedSignature, setDismissedSignature] = useState(() => {
    try { return localStorage.getItem(DISMISS_KEY) || '' } catch { return '' }
  })

  const load = useCallback(async () => {
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden') return
    try {
      const data = await api.listConnectorInstallations({ updatesOnly: true, allWorkspaces: true, compact: true })
      setItems(Array.isArray(data?.items) ? data.items : [])
    } catch {
      // Background notification polling must never disrupt the shell.
    }
  }, [])

  useEffect(() => {
    load()
    const interval = setInterval(load, 60000)
    const onFocus = () => load()
    const onVersionsChanged = (event) => {
      const detail = event?.detail
      if (detail?.workspaceFilter === 'all' && Array.isArray(detail?.summary?.items)) {
        setItems(
          detail.summary.items.filter(
            (item) => item.user_update_available && !item.update_deferred,
          ),
        )
        return
      }
      load()
    }
    window.addEventListener('focus', onFocus)
    window.addEventListener('connector-versions-changed', onVersionsChanged)
    return () => {
      clearInterval(interval)
      window.removeEventListener('focus', onFocus)
      window.removeEventListener('connector-versions-changed', onVersionsChanged)
    }
  }, [load])

  // Hide on the version management page itself (the panel already shows it).
  const onVersionsPage = location.pathname === '/integrations' &&
    new URLSearchParams(location.search || '').get('tab') === 'versions'

  const groups = useMemo(() => groupConnectorUpdates(items), [items])

  const signature = useMemo(
    () => groups.map((group) => group.key).sort().join('|'),
    [groups],
  )

  if (groups.length === 0 || onVersionsPage || signature === dismissedSignature) return null

  const dismiss = () => {
    setDismissedSignature(signature)
    try { localStorage.setItem(DISMISS_KEY, signature) } catch { /* storage unavailable */ }
  }

  const openVersions = () => {
    const params = new URLSearchParams({ tab: 'versions' })
    if (groups.length === 1) {
      const group = groups[0]
      params.set('connector', group.connector_key)
      if (group.items.length === 1 && group.items[0].workspace_id) {
        params.set('workspace', group.items[0].workspace_id)
      }
    }
    navigate(`/integrations?${params.toString()}`)
  }

  const workspaceTotal = groups.reduce((total, group) => total + group.workspace_count, 0)

  return (
    <aside className="cun-toast" role="status" aria-live="polite" aria-label="Connector updates available">
      <div className="cun-head">
        <div>
          <strong>
            {groups.length} connector update{groups.length === 1 ? '' : 's'} available
          </strong>
          <p>
            {workspaceTotal > groups.length
              ? `Applies to ${workspaceTotal} workspace installations. `
              : ''}
            Your installed versions keep working until you choose to upgrade.
          </p>
        </div>
        <button type="button" className="cun-close" aria-label="Dismiss connector update notification" onClick={dismiss}>
          ×
        </button>
      </div>
      <ul className="cun-list">
        {groups.slice(0, 3).map((group) => (
          <li key={group.key} title={group.workspace_names.join(', ')}>
            <span className="cun-info">
              <span className="cun-name">{group.connector_name}</span>
              {group.workspace_label && (
                <span className="cun-scope">{group.workspace_label}</span>
              )}
            </span>
            <span className="cun-versions">{formatUpdateRange(group)}</span>
          </li>
        ))}
      </ul>
      {groups.length > 3 && <p className="cun-more">+{groups.length - 3} more</p>}
      <div className="cun-actions">
        <button type="button" className="primary" onClick={openVersions}>Review updates</button>
        <button type="button" className="ghost" onClick={dismiss}>Remain on current versions</button>
      </div>
    </aside>
  )
}
