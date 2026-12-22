import { useCallback, useEffect, useMemo, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { api } from '../api'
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
      const data = await api.listConnectorInstallations({ updatesOnly: true, allWorkspaces: true })
      setItems(Array.isArray(data?.items) ? data.items : [])
    } catch {
      // Background notification polling must never disrupt the shell.
    }
  }, [])

  useEffect(() => {
    load()
    const interval = setInterval(load, 60000)
    const onFocus = () => load()
    const onVersionsChanged = () => load()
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

  const signature = useMemo(
    () =>
      items
        .map(
          (item) =>
            `${item.workspace_id}:${item.connector_key}@${item.latest_active_version || item.latest_version}`,
        )
        .sort()
        .join('|'),
    [items],
  )

  if (items.length === 0 || onVersionsPage || signature === dismissedSignature) return null

  const dismiss = () => {
    setDismissedSignature(signature)
    try { localStorage.setItem(DISMISS_KEY, signature) } catch { /* storage unavailable */ }
  }

  const openVersions = () => {
    navigate('/integrations?tab=versions')
  }

  return (
    <aside className="cun-toast" role="status" aria-live="polite" aria-label="Connector updates available">
      <div className="cun-head">
        <div>
          <strong>
            {items.length} connector update{items.length === 1 ? '' : 's'} available
          </strong>
          <p>Your installed versions keep working until you choose to upgrade.</p>
        </div>
        <button type="button" className="cun-close" aria-label="Dismiss connector update notification" onClick={dismiss}>
          ×
        </button>
      </div>
      <ul className="cun-list">
        {items.slice(0, 3).map((item) => (
          <li key={`${item.workspace_id}:${item.connector_key}`}>
            <span className="cun-name">
              {item.connector_key.replaceAll('_', ' ')}
              {item.workspace_name ? ` · ${item.workspace_name}` : ''}
            </span>
            <span className="cun-versions">
              v{item.effective_user_version || item.current_version} → v
              {item.latest_active_version || item.latest_version}
            </span>
          </li>
        ))}
      </ul>
      {items.length > 3 && <p className="cun-more">+{items.length - 3} more</p>}
      <div className="cun-actions">
        <button type="button" className="primary" onClick={openVersions}>Review updates</button>
        <button type="button" className="ghost" onClick={dismiss}>Remain on current versions</button>
      </div>
    </aside>
  )
}
