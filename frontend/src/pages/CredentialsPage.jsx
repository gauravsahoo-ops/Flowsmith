import { useEffect, useMemo, useRef, useState, useCallback } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'
import { api } from '../api'
import { escapeHtml } from '../utils/escapeHtml'
import { isTrustedOAuthOrigin } from '../utils/oauthOrigins'
import { useCredentialStore } from '../stores/credentialStore'
import PageHeader from '../components/shared/PageHeader'
import EmptyState from '../components/shared/EmptyState'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import ConfirmDialog from '../components/shared/ConfirmDialog'
import WorkspaceTabs from '../components/shared/WorkspaceTabs'
import { NodeIcon } from '../components/NodeIcons'
import SearchableSelect from '../components/SearchableSelect'
import SalesforceOAuthModal from '../components/SalesforceOAuthModal'
import HubSpotOAuthModal from '../components/HubSpotOAuthModal'
import GoogleOAuthModal from '../components/GoogleOAuthModal'
import DynamicsCrmOAuthModal from '../components/DynamicsCrmOAuthModal'
import LLMCredentialModal from '../components/LLMCredentialModal'
import CredentialSetupGuide from '../components/CredentialSetupGuide'
import ConnectionAuthSettingsModal from '../components/ConnectionAuthSettingsModal'
import { isGoogleManagedOAuth } from '../utils/googleCredentialTypes'
import './CredentialsPage.css'

function canManageCredential(c) {
  if (!c) return false
  if (c.permission) return c.permission === 'manage'
  return c.is_owner !== false
}

function renderConnectionStatusPill(c) {
  const state = (c.expired ? 'REAUTHORIZATION_REQUIRED' : (c.state || 'CONNECTED')).toUpperCase()
  switch (state) {
    case 'NOT_AUTHORIZED':
      return (
        <span className="status-pill status-danger" title="Connected App saved, but no account has been authorized yet" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, background: 'rgba(239, 68, 68, 0.12)', borderColor: 'rgba(239, 68, 68, 0.3)' }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#ef4444' }} />
          <span style={{ color: '#f87171', fontWeight: 600 }}>Not Authorized</span>
        </span>
      )
    case 'CONNECTED':
      return (
        <span className="status-pill status-success" title="Active connection encrypted at rest" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#10b981' }} />
          <span style={{ color: '#34d399', fontWeight: 600 }}>Connected</span>
        </span>
      )
    case 'EXPIRING_SOON':
      return (
        <span className="status-pill" style={{ background: 'rgba(245, 158, 11, 0.12)', borderColor: 'rgba(245, 158, 11, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#f59e0b' }} />
          <span style={{ color: '#f59e0b', fontWeight: 600 }}>Expiring Soon</span>
        </span>
      )
    case 'REFRESH_PENDING':
    case 'REFRESHING':
      return (
        <span className="status-pill" style={{ background: 'rgba(56, 189, 248, 0.12)', borderColor: 'rgba(56, 189, 248, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot status-running" style={{ width: 6, height: 6, borderRadius: '50%', background: '#38bdf8' }} />
          <span style={{ color: '#38bdf8', fontWeight: 600 }}>Refreshing…</span>
        </span>
      )
    case 'MANUAL_ACTION_REQUIRED':
      return (
        <span className="status-pill" style={{ background: 'rgba(249, 115, 22, 0.12)', borderColor: 'rgba(249, 115, 22, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#f97316' }} />
          <span style={{ color: '#f97316', fontWeight: 600 }}>Manual Mode</span>
        </span>
      )
    case 'REAUTHORIZATION_REQUIRED':
      return (
        <span className="status-pill status-warning" style={{ background: 'rgba(245, 158, 11, 0.15)', borderColor: 'rgba(245, 158, 11, 0.35)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#f59e0b' }} />
          <span style={{ color: '#f59e0b', fontWeight: 600 }}>Reconnect Required</span>
        </span>
      )
    case 'PROVIDER_UNAVAILABLE':
      return (
        <span className="status-pill" style={{ background: 'rgba(168, 85, 247, 0.12)', borderColor: 'rgba(168, 85, 247, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#a855f7' }} />
          <span style={{ color: '#c084fc', fontWeight: 600 }}>Provider Unavailable</span>
        </span>
      )
    case 'AUTHENTICATION_FAILED':
      return (
        <span className="status-pill status-danger" style={{ background: 'rgba(239, 68, 68, 0.12)', borderColor: 'rgba(239, 68, 68, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#ef4444' }} />
          <span style={{ color: '#f87171', fontWeight: 600 }}>Auth Failed</span>
        </span>
      )
    case 'DISCONNECTED':
    case 'REVOKED':
      return (
        <span className="status-pill" style={{ background: 'rgba(148, 163, 184, 0.12)', borderColor: 'rgba(148, 163, 184, 0.25)', display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#94a3b8' }} />
          <span style={{ color: '#94a3b8', fontWeight: 600 }}>Disconnected</span>
        </span>
      )
    default:
      return (
        <span className="status-pill status-success" style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#10b981' }} />
          <span style={{ color: '#34d399', fontWeight: 600 }}>Connected</span>
        </span>
      )
  }
}

function formatRelativeTime(value) {
  if (!value) return 'Never'
  const then = new Date(value).getTime()
  if (!Number.isFinite(then)) return '—'
  const seconds = Math.max(0, Math.floor((Date.now() - then) / 1000))
  if (seconds < 60) return 'Just now'
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m ago`
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ago`
  if (seconds < 86400 * 30) return `${Math.floor(seconds / 86400)}d ago`
  return new Date(value).toLocaleDateString()
}

function renderCredentialHealth(c) {
  if (c.last_test_ok === true) {
    return (
      <span className="status-pill status-success" title={`Live test passed ${formatRelativeTime(c.last_tested_at)}`}>
        <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#10b981' }} />
        <span>Verified</span>
      </span>
    )
  }
  if (c.last_test_ok === false) {
    return (
      <span className="status-pill status-danger" title={c.last_test_message || 'Last live test failed'}>
        <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#ef4444' }} />
        <span>Failed</span>
      </span>
    )
  }
  return (
    <span className="hint" title="Run Test Connection to verify this credential live">
      Not tested
    </span>
  )
}

function defaultsFromSchema(schema) {
  const out = {}
  for (const [key, prop] of Object.entries(schema?.properties || {})) {
    if (prop.default !== undefined) out[key] = prop.default
    else if (prop.type === 'boolean') out[key] = false
    else if (prop.type === 'number' || prop.type === 'integer') out[key] = 0
    else out[key] = ''
  }
  return out
}

function defaultCredentialName(serviceName) {
  const base = String(serviceName || '').replace(/\s+credentials?$/i, '').trim()
  return base ? `${base} Connection` : ''
}

// Replace the previous auto-generated name, but never overwrite a name the
// user typed themselves.
function nextCredentialName(previousForm, previousType, selectedType) {
  const current = String(previousForm?.name || '').trim()
  const previousAuto = defaultCredentialName(previousType?.name)
  if (!current || (previousAuto && current === previousAuto)) {
    return defaultCredentialName(selectedType?.name)
  }
  return previousForm.name
}

const OAUTH_CONNECTED_APP_PROVIDERS = [
  { key: 'salesforce', type: 'salesforce', name: 'Salesforce Connected App' },
  { key: 'hubspot', type: 'hubspot', name: 'HubSpot Connected App' },
  { key: 'dynamics_crm', type: 'dynamics_crm', name: 'Dynamics 365 Connected App' },
]

export default function CredentialsPage() {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const storeCreds = useCredentialStore(s => s.credentials)
  const baseCredentials = (storeCreds && storeCreds.length > 0) ? storeCreds : useCredentialStore.getState().credentials
  const [appConfigRows, setAppConfigRows] = useState([])
  const [configRefreshKey, setConfigRefreshKey] = useState(0)
  const credentials = useMemo(
    () => [...(Array.isArray(baseCredentials) ? baseCredentials : []), ...appConfigRows],
    [baseCredentials, appConfigRows],
  )
  const storeTypes = useCredentialStore(s => s.types)
  const types = (storeTypes && storeTypes.length > 0) ? storeTypes : useCredentialStore.getState().types
  const load = useCredentialStore(s => s.load)
  const create = useCredentialStore(s => s.create)
  const remove = useCredentialStore(s => s.remove)
  const logout = useCredentialStore(s => s.logout)
  const connectOAuth = useCredentialStore(s => s.connectOAuth)

  const [search, setSearch] = useState('')
  const [typeFilter, setTypeFilter] = useState('all')
  const [form, setForm] = useState({ name: '', type: '', data: {}, owner_scope: 'user', workspace_id: '', is_template: false })
  const [workspaces, setWorkspaces] = useState([])
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [busy, setBusy] = useState(false)
  const [oauthBusy, setOauthBusy] = useState('')
  const [fallbackUrl, setFallbackUrl] = useState('')
  const [deleteTarget, setDeleteTarget] = useState(null)
  const [logoutTarget, setLogoutTarget] = useState(null)
  const [loading, setLoading] = useState(!useCredentialStore.getState().loaded)
  const [providers, setProviders] = useState([])
  const [predefined, setPredefined] = useState([])
  const [reportOpen, setReportOpen] = useState(false)
  const [testingId, setTestingId] = useState(null)
  const [testResult, setTestResult] = useState(null)
  const [testingAll, setTestingAll] = useState(false)
  const [shareTarget, setShareTarget] = useState(null)
  const [shareRows, setShareRows] = useState([])
  const [shareOptions, setShareOptions] = useState({ users: [], workspaces: [] })
  const [shareKind, setShareKind] = useState('workspace')
  const [shareUserId, setShareUserId] = useState('')
  const [shareWorkspaceId, setShareWorkspaceId] = useState('')
  const [sharePermission, setSharePermission] = useState('use')
  const [shareBusy, setShareBusy] = useState(false)
  const [endUserTarget, setEndUserTarget] = useState(null)
  const [endUserRows, setEndUserRows] = useState([])
  const [endUserBusy, setEndUserBusy] = useState(false)
  const [reconnectingId, setReconnectingId] = useState(null)
  const [editModalOpen, setEditModalOpen] = useState(false)
  const [editTarget, setEditTarget] = useState(null)
  const [editName, setEditName] = useState('')
  const [editData, setEditData] = useState({})
  const [editBusy, setEditBusy] = useState(false)
  const [sfModalOpen, setSfModalOpen] = useState(false)
  const [sfModalData, setSfModalData] = useState(null)
  const [sfManualMode, setSfManualMode] = useState(false)
  const [hsModalOpen, setHsModalOpen] = useState(false)
  const [hsModalData, setHsModalData] = useState(null)
  const [hsModalTab, setHsModalTab] = useState('connection')
  const [dynModalOpen, setDynModalOpen] = useState(false)
  const [dynModalData, setDynModalData] = useState(null)
  const [googleModalOpen, setGoogleModalOpen] = useState(false)
  const [googleModalData, setGoogleModalData] = useState(null)
  const [googleModalService, setGoogleModalService] = useState('google_calendar')

  const resetCredentialFilters = useCallback(() => {
    setSearch('')
    setTypeFilter('all')
  }, [])

  // Saved OAuth Connected App settings are stored as hidden *_oauth_config
  // credentials. Surface them in the list as an unauthorized row until the
  // first real account for that provider is authorized.
  useEffect(() => {
    let alive = true
    Promise.all(
      OAUTH_CONNECTED_APP_PROVIDERS.map((provider) =>
        api.getOAuthConfig(provider.key)
          .then((cfg) => ({ provider, cfg: cfg?.data || cfg }))
          .catch(() => null),
      ),
    ).then((results) => {
      if (!alive) return
      const rows = []
      for (const result of results) {
        if (!result) continue
        const { provider, cfg } = result
        if (!cfg?.configured || cfg.source !== 'database') continue
        const hasRealAccount = (Array.isArray(baseCredentials) ? baseCredentials : []).some(
          (c) => c.type === provider.type,
        )
        if (hasRealAccount) continue
        rows.push({
          id: `appcfg_${provider.key}`,
          name: provider.name,
          type: provider.type,
          auth_method: 'OAuth 2.0',
          credential_mode: 'app_config',
          state: 'NOT_AUTHORIZED',
          expired: false,
          app_config: true,
          provider_key: provider.key,
        })
      }
      setAppConfigRows(rows)
    })
    return () => { alive = false }
  }, [baseCredentials, configRefreshKey])
  const openHubSpotModal = (data = null, tab = 'connection') => {
    setHsModalData(data)
    setHsModalTab(tab)
    setHsModalOpen(true)
  }

  useEffect(() => {
    let alive = true
    api
      .listWorkspaces()
      .then((rows) => {
        if (alive) setWorkspaces(Array.isArray(rows) ? rows : [])
      })
      .catch(() => { if (alive) setWorkspaces([]) })
    return () => { alive = false }
  }, [])

  useEffect(() => {
    const requestedType = searchParams.get('type')
    if (requestedType && types.length > 0) {
      const match = types.find(t => t.type === requestedType || t.type.toLowerCase() === requestedType.toLowerCase())
      if (match) {
        if (match.type === 'llm') {
          setLlmModalData(null)
          setLlmModalOpen(true)
        } else {
          setForm(prev => ({
            ...prev,
            type: match.type,
            name: nextCredentialName(prev, types.find(t => t.type === prev.type), match),
            data: defaultsFromSchema(match.parameters_schema),
          }))
          setTimeout(() => {
            document.getElementById('new-credential-section')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
          }, 150)
        }
      }
    }
  }, [searchParams, types])
  const [llmModalOpen, setLlmModalOpen] = useState(false)
  const [llmModalData, setLlmModalData] = useState(null)
  const [authSettingsModalOpen, setAuthSettingsModalOpen] = useState(false)
  const [authSettingsTarget, setAuthSettingsTarget] = useState(null)
  const [openMenuId, setOpenMenuId] = useState(null)
  const [menuDirection, setMenuDirection] = useState('down')

  const scrollToNewCredential = useCallback(() => {
    const section = document.getElementById('new-credential-section')
    const wrap = document.getElementById('credential-type-select-wrap')
    const scrollTarget = section || wrap

    if (scrollTarget) {
      scrollTarget.scrollIntoView({ behavior: 'smooth', block: 'start' })
    }

    // Explicit scroll on container (.app-content) as well to guarantee scrolling in all browsers
    const container = document.querySelector('.app-content') || document.documentElement || document.body
    if (container && section) {
      const containerRect = container.getBoundingClientRect ? container.getBoundingClientRect() : { top: 0 }
      const sectionRect = section.getBoundingClientRect ? section.getBoundingClientRect() : { top: 0 }
      const targetScroll = (container.scrollTop || 0) + (sectionRect.top - containerRect.top) - 20
      if (typeof container.scrollTo === 'function') {
        container.scrollTo({ top: targetScroll, behavior: 'smooth' })
      }
    }

    // Automatically open the SearchableSelect dropdown and focus its search input
    setTimeout(() => {
      const trigger = wrap?.querySelector('button') || section?.querySelector('button')
      if (trigger && !document.querySelector('[role="listbox"]')) {
        trigger.click()
      }
      if (wrap) {
        wrap.style.transition = 'box-shadow 0.3s ease, border-color 0.3s ease'
        wrap.style.borderRadius = '10px'
        wrap.style.boxShadow = '0 0 0 3px rgba(16, 185, 129, 0.45)'
        setTimeout(() => {
          if (wrap) wrap.style.boxShadow = 'none'
        }, 2200)
      }
      setTimeout(() => {
        const searchInput = document.querySelector('[role="listbox"] input, #credential-type-select-wrap input')
        searchInput?.focus()
      }, 60)
    }, 350)
  }, [])

  const mountedRef = useRef(true)
  const oauthCleanupRef = useRef(null)

  useEffect(() => {
    if (!openMenuId) return
    const handleOutside = (e) => {
      if (!e.target.closest || !e.target.closest('.cred-kebab-menu-container')) {
        setOpenMenuId(null)
      }
    }
    const handleKey = (e) => {
      if (e.key === 'Escape') setOpenMenuId(null)
    }
    document.addEventListener('pointerdown', handleOutside)
    document.addEventListener('keydown', handleKey)
    return () => {
      document.removeEventListener('pointerdown', handleOutside)
      document.removeEventListener('keydown', handleKey)
    }
  }, [openMenuId])

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
      if (oauthCleanupRef.current) {
        oauthCleanupRef.current()
        oauthCleanupRef.current = null
      }
    }
  }, [])

  useEffect(() => {
    load().finally(() => setLoading(false))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    api.listCredentialProviders().then(d => setProviders(Array.isArray(d) ? d : [])).catch(()=>{})
    api.listPredefinedCredentials().then(d => setPredefined(Array.isArray(d) ? d : [])).catch(()=>{})
  }, [])

  // Global listener for OAuth completions from any modal, popup, or tab
  useEffect(() => {
    const handleOAuthCompletion = async (data) => {
      let isSuccess = false
      let providerName = 'Account'

      if (typeof data === 'string') {
        if (data.includes('connected') && !data.includes('failed')) {
          isSuccess = true
          const parts = data.split('_')
          if (parts.length > 1 && parts[0] !== 'oauth') providerName = parts[0]
        }
      } else if (data && typeof data === 'object') {
        const isOAuth = data.source === 'oauth' || data.source === 'salesforce-oauth' || data.provider
        if (isOAuth && (data.ok === true || data.type === 'salesforce-oauth-success' || data.status === 'success' || (typeof data.type === 'string' && data.type.endsWith('-oauth-success')))) {
          isSuccess = true
          if (data.provider) providerName = data.provider
        }
      }

      if (isSuccess) {
        if (mountedRef.current) {
          setNotice(`${providerName.replace(/_/g, ' ')} connected successfully.`)
          setError(null)
          setOauthBusy('')
          setFallbackUrl('')
          setSfModalOpen(false)
          setHsModalOpen(false)
          setGoogleModalOpen(false)
          setDynModalOpen(false)
          resetCredentialFilters()
        }
        await load()
        setTimeout(() => {
          if (mountedRef.current) load()
        }, 400)
      }
    }

    const onMessage = (e) => {
      if (!isTrustedOAuthOrigin(e.origin)) return
      handleOAuthCompletion(e.data)
    }

    const onStorage = (e) => {
      if ((e.key === 'flowsmith_oauth_result' || e.key === 'oauth_success') && e.newValue) {
        try {
          handleOAuthCompletion(JSON.parse(e.newValue))
        } catch {}
      }
    }

    let bc = null
    try {
      if (typeof BroadcastChannel !== 'undefined') {
        bc = new BroadcastChannel('flowsmith_oauth')
        bc.onmessage = (ev) => handleOAuthCompletion(ev.data)
      }
    } catch {}

    window.addEventListener('message', onMessage)
    window.addEventListener('storage', onStorage)

    return () => {
      window.removeEventListener('message', onMessage)
      window.removeEventListener('storage', onStorage)
      if (bc) {
        try { bc.close() } catch {}
      }
    }
  }, [load, resetCredentialFilters])

  const filtered = credentials.filter(c => {
    if (typeFilter !== 'all' && c.type !== typeFilter) return false
    if (search.trim()) {
      const q = search.trim().toLowerCase()
      if (!`${c.name} ${c.type}`.toLowerCase().includes(q)) return false
    }
    return true
  })

  const schema = types.find(t => t.type === form.type)?.parameters_schema
  const secretFields = new Set(types.find(t => t.type === form.type)?.secret_fields || [])
  const selectedTypeMeta = types.find(t => t.type === form.type)
  const selectedUi = selectedTypeMeta?.ui || {}
  const isOAuthType = selectedUi.supports_connect ?? (['salesforce','hubspot','dynamics_crm'].includes(form.type) || isGoogleManagedOAuth(form.type))

  function openConnectedAppModal(providerKey) {
    if (providerKey === 'salesforce') {
      setSfModalData(null)
      setSfModalOpen(true)
    } else if (providerKey === 'hubspot') {
      setHsModalData(null)
      setHsModalOpen(true)
    } else if (providerKey === 'dynamics_crm') {
      setDynModalData(null)
      setDynModalOpen(true)
    } else if (providerKey?.startsWith('google') || providerKey === 'gmail') {
      setGoogleModalService(providerKey)
      setGoogleModalData(null)
      setGoogleModalOpen(true)
    }
  }

  async function handleReconnect(c) {
    setReconnectingId(c.id)
    setError(null)
    setNotice(null)
    setFallbackUrl('')

    // Open popup immediately on user click gesture to prevent browser popup blockers
    let popup = null
    try {
      popup = window.open('about:blank', `oauth-${c.type}`, 'width=560,height=680')
      if (popup && popup.document) {
        popup.document.write(`
          <!DOCTYPE html>
          <html>
            <head>
              <title>Reconnecting ${escapeHtml(c.name) || 'Account'}…</title>
              <style>
                body { font-family: system-ui, -apple-system, sans-serif; background: #0f172a; color: #f8fafc; display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100vh; margin: 0; }
                .spinner { width: 36px; height: 36px; border: 3px solid rgba(255,255,255,0.15); border-top-color: #38bdf8; border-radius: 50%; animation: spin 1s linear infinite; margin-bottom: 16px; }
                @keyframes spin { to { transform: rotate(360deg); } }
                h3 { margin: 0 0 8px; font-size: 16px; }
                p { font-size: 13px; color: #94a3b8; margin: 0; }
              </style>
            </head>
            <body>
              <div class="spinner"></div>
              <h3>Reconnecting ${escapeHtml(c.name) || 'Account'}…</h3>
              <p>Checking active session or preparing authorization…</p>
            </body>
          </html>
        `)
      }
    } catch (err) { console.error('[flowsmith] pages/CredentialsPage.jsx', err) }

    try {
      const res = await api.reconnectCredential(c.id)
      if (res && res.ok && res.refreshed) {
        if (popup && !popup.closed) {
          try { popup.close() } catch {}
        }
        setNotice(res.message || `${c.name} reconnected successfully.`)
        await load()
        return
      }
      if (res && res.ok && res.action === 'none') {
        if (popup && !popup.closed) {
          try { popup.close() } catch {}
        }
        setNotice(res.message || `${c.name} uses a private token and does not need reconnection.`)
        await load()
        return
      }
      if (res && res.action === 'edit') {
        if (popup && !popup.closed) {
          try { popup.close() } catch {}
        }
        setError(res.message || 'Update this credential instead of reconnecting.')
        setEditTarget(c)
        setEditName(c.name)
        setEditData({})
        setEditModalOpen(true)
        return
      }
      if (res && res.action === 'configure') {
        if (popup && !popup.closed) {
          try { popup.close() } catch {}
        }
        setError(res.message || 'OAuth app credentials are not configured. Open Provider Settings.')
        if (c.type === 'hubspot') {
          openHubSpotModal(c)
        } else if (c.type === 'salesforce') {
          setSfModalData(c)
          setSfModalOpen(true)
        } else if (c.type === 'dynamics_crm') {
          setDynModalData(c)
          setDynModalOpen(true)
        }
        return
      }
      if (res && res.ok === false && res.code === 'NOT_FOUND') {
        if (popup && !popup.closed) {
          try { popup.close() } catch {}
        }
        setError('Credential not found. Refreshing list…')
        await load()
        return
      }
      const loginUrl = res?.login_url || undefined
      // Navigate existing popup window seamlessly to provider authorization
      await handleOAuth(c.type, loginUrl, 'login', { credential_id: c.id }, popup)
    } catch (err) {
      if (popup && !popup.closed) {
        try { popup.close() } catch {}
      }
      if (err && err.status === 404) {
        setError('Credential not found. Refreshing list…')
        try { await load() } catch (err) { console.error('[flowsmith] pages/CredentialsPage.jsx', err) }
        return
      }
      const msg = (err && err.message) || ''
      setError(msg || 'Reconnect failed.')
    } finally {
      setReconnectingId(null)
    }
  }

  async function handleOAuth(provider, loginUrl, prompt, extra = {}, popupWindow = null) {
    setOauthBusy(provider); setError(null); setNotice(null); setFallbackUrl('')
    let w = popupWindow
    try {
      const { authorizeUrl } = await connectOAuth(provider, loginUrl, prompt, extra)
      if (!authorizeUrl) throw new Error('Failed to get authorization URL')
      if (!/^https?:\/\//i.test(authorizeUrl)) throw new Error('Server returned an invalid authorization URL.')
      setFallbackUrl(authorizeUrl)

      if (w && !w.closed) {
        try {
          w.location.href = authorizeUrl
        } catch {
          w = window.open(authorizeUrl, `oauth-${provider}`, 'width=560,height=680')
        }
      } else {
        w = window.open(authorizeUrl, `oauth-${provider}`, 'width=560,height=680')
      }

      let handled = false

      let bc = null
      let pollClosed = null
      let timeoutTimer = null

      const cleanupListeners = () => {
        window.removeEventListener('message', messageHandler)
        window.removeEventListener('storage', storageHandler)
        if (bc) {
          try { bc.close() } catch {}
          bc = null
        }
        if (pollClosed) {
          clearInterval(pollClosed)
          pollClosed = null
        }
        if (timeoutTimer) {
          clearTimeout(timeoutTimer)
          timeoutTimer = null
        }
        oauthCleanupRef.current = null
      }
      oauthCleanupRef.current = cleanupListeners

      const processResult = (msg) => {
        if (!msg || typeof msg !== 'object') return
        const isOAuth = msg.source === 'oauth' || msg.source === 'salesforce-oauth'
        const isSuccess = msg.type === 'salesforce-oauth-success' || (typeof msg.type === 'string' && msg.type.endsWith('-oauth-success')) || (msg.ok === true) || msg.status === 'success'
        const isError = msg.type === 'salesforce-oauth-error' || (typeof msg.type === 'string' && msg.type.endsWith('-oauth-error')) || (msg.ok === false) || msg.status === 'error'
        if (!isOAuth || (!isSuccess && !isError)) return
        if (msg.provider && msg.provider !== provider) return
        handled = true

        if (isSuccess || msg.ok) {
          if (mountedRef.current) {
            setNotice(`${msg.provider || provider} connected successfully.`)
            setError(null)
            setOauthBusy('')
            setFallbackUrl('')
          }
          cleanupListeners()
          load().finally(() => {
            setTimeout(() => { if (mountedRef.current) load() }, 400)
          })
          if (w && !w.closed) {
            try { w.close() } catch {}
          }
        } else {
          // Double-check if the credential actually got created/connected on the backend
          // before showing an error banner to the user.
          setTimeout(async () => {
            try {
              const resCreds = await load()
              const target = msg.provider || provider
              const exists = Array.isArray(resCreds) && resCreds.some(c => c.type === target || (target?.startsWith('google') && c.type.startsWith('google')))
              if (exists && mountedRef.current) {
                setNotice(`${(target || 'Account').replace(/_/g, ' ')} connected successfully.`)
                setError(null)
                setOauthBusy('')
                setFallbackUrl('')
                return
              }
            } catch {}
            if (mountedRef.current) {
              setError(msg.error || 'Authorization failed.')
              setNotice(null)
              setOauthBusy('')
              setFallbackUrl('')
            }
          }, 800)
          cleanupListeners()
          if (w && !w.closed) {
            try { w.close() } catch {}
          }
        }
      }

      const messageHandler = (event) => {
        if (!isTrustedOAuthOrigin(event.origin)) {
          console.warn('OAuth message from unexpected origin rejected', event.origin)
          return
        }
        processResult(event.data)
      }

      const storageHandler = (event) => {
        if ((event.key === 'flowsmith_oauth_result' || event.key === 'oauth_success') && event.newValue) {
          try {
            processResult(JSON.parse(event.newValue))
          } catch (err) { console.error('[flowsmith] pages/CredentialsPage.jsx', err) }
        }
      }

      window.addEventListener('message', messageHandler)
      window.addEventListener('storage', storageHandler)
      try {
        if (typeof BroadcastChannel !== 'undefined') {
          bc = new BroadcastChannel('flowsmith_oauth')
          bc.onmessage = (event) => {
            if (event?.data) processResult(event.data)
          }
        }
      } catch (err) { console.error('[flowsmith] pages/CredentialsPage.jsx', err) }

      if (!w) {
        if (mountedRef.current) {
          setError('Popup was blocked by your browser. Click the "Authorize in New Tab" button below to finish connecting.')
        }
        return
      }

      // Detect popup closed
      pollClosed = setInterval(() => {
        if (w.closed) {
          if (!handled && mountedRef.current) {
            setOauthBusy('')
            // Check if backend completed connection in the background
            setTimeout(async () => {
              if (mountedRef.current) {
                const creds = await load()
                const exists = Array.isArray(creds) && creds.some(c => c.type === provider || (provider.startsWith('google') && c.type.startsWith('google')))
                if (exists) {
                  setNotice(`${provider.replace(/_/g, ' ')} connected successfully.`)
                  setError(null)
                }
              }
            }, 800)
          }
          cleanupListeners()
        }
      }, 500)
      timeoutTimer = setTimeout(() => {
        if (mountedRef.current) {
          setError('Authorization timed out. Close the popup and try again.')
          setOauthBusy('')
          setFallbackUrl('')
        }
        cleanupListeners()
        if (w && !w.closed) {
          try { w.close() } catch {}
        }
      }, 120000)
    } catch (e) {
      if (w && !w.closed) {
        try { w.close() } catch {}
      }
      if (mountedRef.current) {
        const msg = e.message || ''
        setError(msg || 'Authorization failed.')
        setOauthBusy('')
        setFallbackUrl('')
      }
    }
  }

  async function openShareModal(c) {
    setShareTarget(c)
    setShareRows([])
    setShareOptions({ users: [], workspaces: [] })
    setShareKind('workspace')
    setShareUserId('')
    setShareWorkspaceId('')
    setSharePermission('use')
    setShareBusy(true)
    setError(null)
    try {
      const [shares, targets] = await Promise.all([
        api.listCredentialShares(c.id),
        api.credentialShareTargets(),
      ])
      setShareRows(Array.isArray(shares) ? shares : [])
      setShareOptions({
        users: Array.isArray(targets?.users) ? targets.users : [],
        workspaces: Array.isArray(targets?.workspaces) ? targets.workspaces : [],
      })
      if (Array.isArray(targets?.workspaces) && targets.workspaces.length > 0) {
        setShareWorkspaceId(targets.workspaces[0].id)
      }
      if (Array.isArray(targets?.users) && targets.users.length > 0) {
        setShareUserId(String(targets.users[0].id))
      }
    } catch (err) {
      setError(err?.message || 'Failed to load credential sharing.')
    } finally {
      setShareBusy(false)
    }
  }

  async function handleAddShare(e) {
    e.preventDefault()
    if (!shareTarget) return
    setShareBusy(true)
    setError(null)
    try {
      await api.createCredentialShare(shareTarget.id, {
        target_user_id: shareKind === 'user' ? Number(shareUserId) : null,
        target_workspace_id: shareKind === 'workspace' ? shareWorkspaceId : null,
        permission: sharePermission,
      })
      const shares = await api.listCredentialShares(shareTarget.id)
      setShareRows(Array.isArray(shares) ? shares : [])
      setNotice('Credential sharing updated.')
    } catch (err) {
      setError(err?.message || 'Failed to update credential sharing.')
    } finally {
      setShareBusy(false)
    }
  }

  async function openEndUserConnections(c) {
    setEndUserTarget(c)
    setEndUserRows([])
    setEndUserBusy(true)
    setError(null)
    try {
      const rows = await api.listEndUserConnections(c.id)
      setEndUserRows(Array.isArray(rows) ? rows : [])
    } catch (err) {
      setError(err?.message || 'Failed to load end-user connections.')
    } finally {
      setEndUserBusy(false)
    }
  }

  async function handleRemoveEndUserConnection(connectionId) {
    if (!endUserTarget) return
    setEndUserBusy(true)
    setError(null)
    try {
      await api.deleteEndUserConnection(endUserTarget.id, connectionId)
      const rows = await api.listEndUserConnections(endUserTarget.id)
      setEndUserRows(Array.isArray(rows) ? rows : [])
      setNotice('End-user connection removed.')
    } catch (err) {
      setError(err?.message || 'Failed to remove end-user connection.')
    } finally {
      setEndUserBusy(false)
    }
  }

  async function handleRemoveShare(shareId) {
    if (!shareTarget) return
    setShareBusy(true)
    setError(null)
    try {
      await api.deleteCredentialShare(shareTarget.id, shareId)
      const shares = await api.listCredentialShares(shareTarget.id)
      setShareRows(Array.isArray(shares) ? shares : [])
      setNotice('Credential access removed.')
    } catch (err) {
      setError(err?.message || 'Failed to remove credential access.')
    } finally {
      setShareBusy(false)
    }
  }

  async function handleTestAll() {
    const candidates = filtered.filter(c => !c.app_config)
    if (candidates.length === 0) return
    setTestingAll(true)
    setError(null)
    setTestResult(null)
    let passed = 0
    let failed = 0
    for (const c of candidates) {
      try {
        const res = await api.testCredential(c.id)
        if (res?.ok) passed += 1
        else failed += 1
      } catch {
        failed += 1
      }
    }
    try { await load() } catch { /* list refresh is best-effort */ }
    setTestResult({
      ok: failed === 0,
      name: 'Credential health check',
      message: `${passed} passed, ${failed} failed across ${candidates.length} credential${candidates.length === 1 ? '' : 's'}.`,
    })
    setTestingAll(false)
  }

  async function handleCreate(e) {
    e.preventDefault()
    if (!form.name.trim()) {
      setError('Please enter a name for this credential before saving.')
      return
    }
    if (!form.type) {
      setError('Please select a credential type.')
      return
    }
    setBusy(true)
    setError(null)
    try {
      await create({
        name: form.name.trim(),
        type: form.type,
        data: form.data,
        owner_scope: form.owner_scope || 'user',
        workspace_id: form.owner_scope === 'workspace' ? form.workspace_id : null,
        is_template: Boolean(form.is_template),
      })
      setForm({ name: '', type: '', data: {}, owner_scope: 'user', workspace_id: '', is_template: false })
      resetCredentialFilters()
      setNotice('Credential created.')
    } catch (err) {
      setError((err && err.message) || 'Failed to save credential.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="page credentials-page">
      <PageHeader
        title="Credentials"
        description="Manage encrypted connections used by your workflows. Secrets are stored encrypted and never shown again."
        actions={
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <button
              className="ghost"
              onClick={handleTestAll}
              disabled={testingAll || credentials.filter(c => !c.app_config).length === 0}
              title="Run a live test against every visible credential"
            >
              {testingAll ? 'Testing…' : 'Test all'}
            </button>
            <button
              className="primary"
              onClick={scrollToNewCredential}
            >
              + New Credential
            </button>
          </div>
        }
      />
      <WorkspaceTabs />

      <div className="toolbar">
        <input
          className="search-input"
          type="search"
          name="credential-search"
          placeholder="Search credentials…"
          value={search}
          onChange={e => setSearch(e.target.value)}
          aria-label="Search credentials"
          autoComplete="off"
          autoCorrect="off"
          autoCapitalize="off"
          spellCheck={false}
          data-lpignore="true"
          data-1p-ignore="true"
        />
        <select className="glass-select" value={typeFilter} onChange={e => setTypeFilter(e.target.value)} aria-label="Filter by type">
          <option value="all">All types</option>
          {types.map(t => <option key={t.type} value={t.type}>{t.name}</option>)}
        </select>
        <span className="hint">{credentials.length > 0 ? `${filtered.length} of ${credentials.length} shown` : 'No credentials yet'}</span>
      </div>

      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}
      {fallbackUrl && (
        <div className="banner-inline ok" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12, margin: '10px 0', padding: '12px 16px', background: 'rgba(59, 130, 246, 0.1)', border: '1px solid rgba(59, 130, 246, 0.3)' }}>
          <div>
            <strong>Interactive Authorization Required</strong>
            <div style={{ fontSize: 13, opacity: 0.85, marginTop: 2 }}>
              If the popup did not open automatically, click the button to complete authorization in a new tab.
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <a
              href={fallbackUrl}
              target="_blank"
              rel="noopener noreferrer"
              className="primary"
              style={{ display: 'inline-flex', alignItems: 'center', gap: 6, padding: '6px 14px', borderRadius: 6, textDecoration: 'none', background: 'var(--accent, #3b82f6)', color: '#fff', fontWeight: 600 }}
            >
              Authorize in New Tab ↗
            </a>
            <button className="ghost small" onClick={() => setFallbackUrl('')} style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        </div>
      )}
      {testResult && (
        <div className={`banner-inline ${testResult.ok ? 'ok' : 'err'}`} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderRadius: 8, padding: '10px 14px', margin: '12px 0' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {testResult.ok ? (
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#34d399" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="20 6 9 17 4 12" />
              </svg>
            ) : (
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="#f87171" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                <line x1="12" y1="9" x2="12" y2="13" />
                <line x1="12" y1="17" x2="12.01" y2="17" />
              </svg>
            )}
            <span>
              <strong>{testResult.name || testResult.id}:</strong>{' '}
              {testResult.message || (testResult.ok ? 'Connection test passed' : 'Test failed')}
              {testResult.identity && (
                <span className="hint" style={{ marginLeft: 6, opacity: 0.9 }}>({testResult.identity})</span>
              )}
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {!testResult.ok && credentials.some(x => x.id === testResult.id && (['salesforce','hubspot','dynamics_crm'].includes(x.type) || isGoogleManagedOAuth(x.type))) && (
              <button
                type="button"
                className="primary small"
                onClick={() => {
                  const cred = credentials.find(x => x.id === testResult.id)
                  if (cred) handleReconnect(cred)
                }}
                disabled={reconnectingId === testResult.id}
                style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, padding: '4px 10px', background: '#f59e0b', borderColor: '#d97706', color: '#000', fontWeight: 600 }}
              >
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                  <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67" />
                </svg>
                <span>{reconnectingId === testResult.id ? 'Reconnecting…' : 'Reconnect Now'}</span>
              </button>
            )}
            <button className="ghost small" onClick={() => setTestResult(null)} aria-label="Dismiss" style={{ display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        </div>
      )}

      {loading ? <LoadingSkeleton rows={4} /> : filtered.length === 0 ? (
        credentials.length === 0 ? (
          <EmptyState
            icon="credentials"
            badge="Vault Encrypted"
            title="No credentials configured yet"
            description="Securely store API keys, OAuth2 tokens, and database credentials with AES-256 GCM encryption at rest."
            guidance="Secrets are injected strictly at execution runtime and are never exposed in logs or canvas state."
            highlights={[
              {
                icon: (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
                ),
                title: 'AES-256 GCM Storage',
                desc: 'Hardware-grade cryptographic security for sensitive tokens and passwords.',
              },
              {
                icon: (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><path d="m15.5 7.5 3 3L22 7l-3-3"/><circle cx="7.5" cy="16.5" r="4.5"/><line x1="10.5" y1="13.5" x2="17" y2="7"/></svg>
                ),
                title: 'Native OAuth2 Flows',
                desc: 'One-click consent for Salesforce, HubSpot, Google, and Microsoft.',
              },
              {
                icon: (
                  <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2"/></svg>
                ),
                title: 'Automated Token Refresh',
                desc: 'Silent background refresh before expiration ensures zero pipeline downtime.',
              },
            ]}
            action={
              <button
                className="primary"
                onClick={scrollToNewCredential}
              >
                Add first credential
              </button>
            }
            secondaryAction={
              <button
                className="ghost"
                onClick={() => navigate('/integrations')}
              >
                Explore connector catalog
              </button>
            }
          />
        ) : (
          <EmptyState
            icon="search"
            title="No credentials match"
            description={`No credentials match “${search}” with type filter “${typeFilter}”.`}
            action={<button className="ghost" onClick={() => { setSearch(''); setTypeFilter('all') }}>Clear search</button>}
          />
        )
      ) : (
        <div className="table-wrap creds-table-wrap">
          <table className="data-table">
            <thead><tr><th>Name</th><th>Type</th><th>Auth Method</th><th>Status</th><th>Health</th><th>Last used</th><th>Owner</th><th style={{ textAlign: 'right', paddingRight: '20px' }}>Actions</th></tr></thead>
            <tbody>
              {filtered.map(c => (
                <tr key={c.id}>
                  <td>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                      <div style={{ width: 30, height: 30, display: 'flex', alignItems: 'center', justifyContent: 'center', background: 'rgba(255,255,255,0.04)', borderRadius: 8, border: '1px solid rgba(255,255,255,0.08)', flexShrink: 0 }}>
                        <NodeIcon type={c.type} size={26} />
                      </div>
                      <div>
                        <strong>{c.name}</strong>
                        {c.is_template && (
                          <span className="badge" style={{ marginLeft: 6, fontSize: 10, background: 'rgba(167,139,250,0.12)', color: '#c4b5fd' }}>
                            End-user template
                          </span>
                        )}
                        <div className="hint" style={{ fontSize: 11 }}>{c.id.slice(0,8)}</div>
                      </div>
                    </div>
                  </td>
                  <td>
                    <span
                      className="badge"
                      style={{
                        background: `${{
                          salesforce: '#00a1e0',
                          hubspot: '#ff7a59',
                          dynamics_crm: '#0078d4',
                          google_sheets: '#0f9d58',
                          google_drive: '#4285f4',
                          google_calendar: '#4285f4',
                          gmail: '#ea4335',
                          postgres: '#38bdf8',
                          mysql: '#00758f',
                          redis: '#f43f5e',
                          mongodb: '#10b981',
                          openai: '#10a37f',
                          slack: '#a855f7',
                          telegram: '#38bdf8',
                        }[c.type] || '#34d399'}18`,
                        color: {
                          salesforce: '#38bdf8',
                          hubspot: '#fb923c',
                          dynamics_crm: '#38bdf8',
                          google_sheets: '#34d399',
                          google_drive: '#60a5fa',
                          google_calendar: '#60a5fa',
                          gmail: '#f87171',
                          postgres: '#38bdf8',
                          mysql: '#38bdf8',
                          redis: '#fb7185',
                          mongodb: '#34d399',
                          openai: '#34d399',
                          slack: '#c084fc',
                          telegram: '#38bdf8',
                        }[c.type] || '#6ee7b7',
                        borderColor: 'rgba(255, 255, 255, 0.12)',
                        fontWeight: 600,
                        textTransform: 'capitalize'
                      }}
                    >
                      {c.type === 'llm' ? (
                        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}>
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" style={{ color: '#38bdf8' }}>
                            <rect x="2" y="2" width="20" height="8" rx="2" ry="2" />
                            <rect x="2" y="14" width="20" height="8" rx="2" ry="2" />
                            <line x1="6" y1="6" x2="6.01" y2="6" />
                            <line x1="6" y1="18" x2="6.01" y2="18" />
                          </svg>
                          <span>LLM</span>
                          {c.data?.provider && <span style={{ opacity: 0.85, fontWeight: 400 }}>({c.data.provider})</span>}
                        </span>
                      ) : (
                        c.type.replace(/_/g, ' ')
                      )}
                    </span>
                    {c.type === 'llm' && c.data?.selected_model && (
                      <div style={{ marginTop: 3 }}>
                        <span className="badge" style={{ background: 'rgba(56, 189, 248, 0.12)', color: '#38bdf8', fontSize: 10.5, border: '1px solid rgba(56, 189, 248, 0.25)' }}>
                          {c.data.selected_model}
                        </span>
                      </div>
                    )}
                  </td>
                  <td>
                    <span style={{ fontSize: 12, color: 'var(--muted)', fontWeight: 500, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                      <span>{c.auth_method || types.find(t => t.type === c.type)?.auth_method || 'API Key'}</span>
                      {c.credential_mode === 'private_token' ? (
                        <span className="badge" style={{ fontSize: 10, background: 'rgba(251, 146, 60, 0.12)', color: '#fb923c' }}>Private token</span>
                      ) : c.mode === 'manual' ? (
                        <span className="badge" style={{ fontSize: 10, background: 'rgba(249, 115, 22, 0.12)', color: '#f97316' }}>Manual</span>
                      ) : c.supports_refresh === true ? (
                        <span className="badge" style={{ fontSize: 10, background: 'rgba(16, 185, 129, 0.12)', color: '#34d399' }}>Auto-renew</span>
                      ) : null}
                    </span>
                  </td>
                  <td>
                    {c.is_template ? (
                      <span className={`status-pill ${c.end_user_connected ? 'status-success' : 'status-danger'}`}>
                        <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: c.end_user_connected ? '#10b981' : '#ef4444' }} />
                        <span style={{ color: c.end_user_connected ? '#34d399' : '#f87171', fontWeight: 600 }}>
                          {c.end_user_connected ? 'Your account connected' : 'Connect your account'}
                        </span>
                      </span>
                    ) : renderConnectionStatusPill(c)}
                  </td>
                  <td>
                    {renderCredentialHealth(c)}
                  </td>
                  <td>
                    <span className="hint" title={c.last_used_at || 'Not used by an execution yet'}>
                      {formatRelativeTime(c.last_used_at)}
                    </span>
                  </td>
                  <td>
                    <span className="badge" style={{ fontSize: 10.5 }}>
                      {c.owner_scope === 'workspace'
                        ? 'Workspace'
                        : c.is_owner === false
                          ? 'Shared'
                          : 'You'}
                    </span>
                  </td>
                  <td style={{ textAlign: 'right', paddingRight: '20px', whiteSpace: 'nowrap' }}>
                    <div className="cred-actions-cell">
                      {c.is_template ? (
                        <button
                          type="button"
                          className="primary small cred-action-btn"
                          onClick={() => handleOAuth(c.type, '', 'login', { credential_id: c.id, template_id: c.id })}
                          title="Connect your own account to this end-user template"
                        >
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                            <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
                            <polyline points="10 17 15 12 10 7" />
                            <line x1="15" y1="12" x2="3" y2="12" />
                          </svg>
                          <span>{c.end_user_connected ? 'Reconnect account' : 'Connect my account'}</span>
                        </button>
                      ) : c.app_config ? (
                        <button
                          type="button"
                          className="primary small cred-action-btn"
                          onClick={() => openConnectedAppModal(c.provider_key || c.type)}
                          title="Authorize an account with this saved Connected App"
                        >
                          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                            <path d="M15 3h4a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2h-4" />
                            <polyline points="10 17 15 12 10 7" />
                            <line x1="15" y1="12" x2="3" y2="12" />
                          </svg>
                          <span>Connect account</span>
                        </button>
                      ) : (
                      <>
                      {canManageCredential(c) && c.expired && (['salesforce','hubspot','dynamics_crm'].includes(c.type) || isGoogleManagedOAuth(c.type)) && (
                        <button
                          type="button"
                          className="primary small cred-action-btn cred-btn-expired"
                          onClick={() => handleReconnect(c)}
                          disabled={reconnectingId === c.id}
                          title="Session expired — click to renew token"
                        >
                          {reconnectingId === c.id ? (
                            <>
                              <span className="dot status-running" style={{ width: 6, height: 6 }} />
                              <span>Reconnecting…</span>
                            </>
                          ) : (
                            <>
                              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                                <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67" />
                              </svg>
                              <span>Reconnect</span>
                            </>
                          )}
                        </button>
                      )}

                      <div className="cred-kebab-menu-container">
                        <button
                          type="button"
                          className={`ghost small cred-kebab-trigger ${openMenuId === c.id ? 'is-active' : ''}`}
                          onClick={(e) => {
                            e.stopPropagation()
                            if (openMenuId === c.id) {
                              setOpenMenuId(null)
                            } else {
                              try {
                                const rect = e.currentTarget.getBoundingClientRect()
                                const spaceBelow = (window?.innerHeight || 800) - rect.bottom
                                setMenuDirection(spaceBelow < 260 ? 'up' : 'down')
                              } catch {
                                setMenuDirection('down')
                              }
                              setOpenMenuId(c.id)
                            }
                          }}
                          aria-label="Credential actions"
                          aria-haspopup="menu"
                          aria-expanded={openMenuId === c.id}
                          title="More actions"
                        >
                          <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor">
                            <circle cx="5" cy="12" r="2" />
                            <circle cx="12" cy="12" r="2" />
                            <circle cx="19" cy="12" r="2" />
                          </svg>
                        </button>

                        {(openMenuId === c.id || typeof window === 'undefined') && (
                          <div className={`cred-dropdown-popover cred-dropdown-${menuDirection} ${openMenuId === c.id ? 'is-open' : ''}`} role="menu">
                            <button
                              type="button"
                              className="ghost small cred-menu-item"
                              role="menuitem"
                              onClick={async () => {
                                setOpenMenuId(null)
                                setTestingId(c.id)
                                setTestResult(null)
                                try {
                                  const r = await api.testCredential(c.id)
                                  setTestResult({ ...r, id: c.id, name: c.name })
                                } catch (e) {
                                  setTestResult({ ok: false, message: e.message, id: c.id, name: c.name })
                                } finally {
                                  setTestingId(null)
                                }
                              }}
                              disabled={testingId === c.id}
                              title="Test connection with live service"
                            >
                              <span className="cred-menu-item-icon" style={{ color: '#38bdf8' }}>
                                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                                  <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
                                </svg>
                              </span>
                              <span>{testingId === c.id ? 'Testing connection…' : 'Test Connection'}</span>
                            </button>

                            <button
                              type="button"
                              className="ghost small cred-menu-item"
                              role="menuitem"
                              onClick={() => {
                                setOpenMenuId(null)
                                setAuthSettingsTarget(c)
                                setAuthSettingsModalOpen(true)
                              }}
                              title="Configure automatic vs. manual recovery, notifications, and view audit events"
                            >
                              <span className="cred-menu-item-icon" style={{ color: '#34d399' }}>
                                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                  <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
                                </svg>
                              </span>
                              <span>Recovery &amp; Alerts</span>
                            </button>

                            {canManageCredential(c) && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  openShareModal(c)
                                }}
                                title="Share this credential with users or a workspace"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#a78bfa' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <circle cx="18" cy="5" r="3" />
                                    <circle cx="6" cy="12" r="3" />
                                    <circle cx="18" cy="19" r="3" />
                                    <line x1="8.59" y1="13.51" x2="15.42" y2="17.49" />
                                    <line x1="15.41" y1="6.51" x2="8.59" y2="10.49" />
                                  </svg>
                                </span>
                                <span>Share Credential</span>
                              </button>
                            )}

                            {c.is_template && canManageCredential(c) && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  openEndUserConnections(c)
                                }}
                                title="See which users connected their own account"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#38bdf8' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
                                    <circle cx="9" cy="7" r="4" />
                                    <polyline points="16 11 18 13 22 9" />
                                  </svg>
                                </span>
                                <span>Manage Connections</span>
                              </button>
                            )}

                            {canManageCredential(c) && (!['salesforce','hubspot','dynamics_crm', 'llm'].includes(c.type) || c.credential_mode === 'private_token') && !isGoogleManagedOAuth(c.type) && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setEditTarget(c)
                                  setEditName(c.name)
                                  setEditData({})
                                  setEditModalOpen(true)
                                }}
                                title="Rotate secrets or edit credential"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#94a3b8' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <path d="M11 4H4a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-7" />
                                    <path d="M18.5 2.5a2.121 2.121 0 0 1 3 3L12 15l-4 1 1-4 9.5-9.5z" />
                                  </svg>
                                </span>
                                <span>Edit Credential</span>
                              </button>
                            )}

                            {canManageCredential(c) && c.type === 'llm' && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setLlmModalData(c)
                                  setLlmModalOpen(true)
                                }}
                                title="Configure LLM provider & discover available models"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#34d399' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                    <polygon points="12 2 2 7 12 12 22 7 12 2" />
                                    <polyline points="2 17 12 22 22 17" />
                                    <polyline points="2 12 12 17 22 12" />
                                  </svg>
                                </span>
                                <span>Configure Provider & Models</span>
                              </button>
                            )}

                            {canManageCredential(c) && (['salesforce','hubspot','dynamics_crm'].includes(c.type) || isGoogleManagedOAuth(c.type)) && (
                              <button
                                type="button"
                                className={`${c.expired ? 'primary small cred-menu-item-alert' : 'ghost small'} cred-menu-item`}
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  if (c.credential_mode === 'private_token') {
                                    setEditTarget(c)
                                    setEditName(c.name)
                                    setEditData({})
                                    setEditModalOpen(true)
                                  } else {
                                    handleReconnect(c)
                                  }
                                }}
                                disabled={reconnectingId === c.id}
                                title={c.credential_mode === 'private_token'
                                  ? 'Update the service key'
                                  : (c.expired ? 'Session expired — click Reconnect to re-authenticate or refresh token' : 'Auto-reconnect or renew token')}
                              >
                                <span className="cred-menu-item-icon" style={{ color: c.expired ? '#f59e0b' : '#34d399' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                                    <path d="M21.5 2v6h-6M21.34 15.57a10 10 0 1 1-.57-8.38l5.67-5.67" />
                                  </svg>
                                </span>
                                <span>{c.credential_mode === 'private_token' ? 'Update Token' : (reconnectingId === c.id ? 'Reconnecting…' : (c.expired ? 'Renew Session (Reconnect)' : 'Reconnect'))}</span>
                              </button>
                            )}

                            {canManageCredential(c) && c.type === 'salesforce' && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setSfModalData(c)
                                  setSfModalOpen(true)
                                }}
                                title="Open Salesforce OAuth2 settings (Client ID, Secret, Redirect URL, Domains)"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#38bdf8' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <circle cx="12" cy="12" r="3" />
                                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                                  </svg>
                                </span>
                                <span>Provider Settings</span>
                              </button>
                            )}

                            {canManageCredential(c) && c.type === 'hubspot' && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  openHubSpotModal(c)
                                }}
                                title="Open HubSpot OAuth / Service Key settings (Client ID, Secret, Service Key)"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#fb923c' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <circle cx="12" cy="12" r="3" />
                                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                                  </svg>
                                </span>
                                <span>Provider Settings</span>
                              </button>
                            )}

                            {c.type === 'hubspot' && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  openHubSpotModal(null, 'guide')
                                }}
                                title="Open the HubSpot OAuth and service-key setup guide"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#ff7a59' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <path d="M4 19.5v-15A2.5 2.5 0 0 1 6.5 2H20v20H6.5a2.5 2.5 0 0 1-2.5-2.5Z" />
                                    <path d="M6 6h10" />
                                    <path d="M6 10h10" />
                                  </svg>
                                </span>
                                <span>Setup Guide</span>
                              </button>
                            )}

                            {canManageCredential(c) && c.type === 'dynamics_crm' && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setDynModalData(c)
                                  setDynModalOpen(true)
                                }}
                                title="Open Microsoft Dynamics 365 OAuth / Service Principal settings"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#38bdf8' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <circle cx="12" cy="12" r="3" />
                                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                                  </svg>
                                </span>
                                <span>Provider Settings</span>
                              </button>
                            )}

                            {canManageCredential(c) && (c.type === 'gmail' || isGoogleManagedOAuth(c.type)) && (
                              <button
                                type="button"
                                className="ghost small cred-menu-item"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setGoogleModalService(c.type)
                                  setGoogleModalData(c)
                                  setGoogleModalOpen(true)
                                }}
                                title="Open Google Cloud OAuth2 settings (Client ID, Secret, Redirect URIs)"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#ea4335' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <circle cx="12" cy="12" r="3" />
                                    <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                                  </svg>
                                </span>
                                <span>Provider Settings</span>
                              </button>
                            )}

                            {canManageCredential(c) && <div className="cred-menu-divider" />}

                            {canManageCredential(c) && (['salesforce','hubspot','dynamics_crm'].includes(c.type) || isGoogleManagedOAuth(c.type) ? (
                              <button
                                type="button"
                                className="ghost small cred-menu-item cred-menu-item-danger"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setLogoutTarget(c)
                                }}
                                title="Revoke session and tokens on provider and disconnect completely"
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#f43f5e' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
                                    <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4M16 17l5-5-5-5M21 12H9" />
                                  </svg>
                                </span>
                                <span>Disconnect &amp; Revoke</span>
                              </button>
                            ) : (
                              <button
                                type="button"
                                className="ghost small cred-menu-item cred-menu-item-danger"
                                role="menuitem"
                                onClick={() => {
                                  setOpenMenuId(null)
                                  setDeleteTarget(c)
                                }}
                                title={['database','postgres','mysql','redis','mongodb'].includes(c.type) ? 'Delete connection string' : 'Delete credential'}
                              >
                                <span className="cred-menu-item-icon" style={{ color: '#f43f5e' }}>
                                  <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                                    <polyline points="3 6 5 6 21 6" />
                                    <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                                  </svg>
                                </span>
                                <span>Delete</span>
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                      </>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      <section className="card" style={{ marginTop: 16 }}>
        <button className="ghost" onClick={() => setReportOpen(v => !v)} style={{ width: '100%', textAlign: 'left', display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="cfg-caret">{reportOpen ? '▾' : '▸'}</span>
          <span style={{ fontWeight: 600 }}>Provider Capability Report</span>
          <span className="hint" style={{ marginLeft: 'auto', fontSize: 11 }}>{providers.length} auth providers · {predefined.length} presets</span>
        </button>
        {reportOpen && (
          <div style={{ marginTop: 12 }}>
            <h3 style={{ fontSize: 12, textTransform: 'uppercase', color: 'var(--muted)', margin: '8px 0 6px' }}>Generic Auth Providers</h3>
            <div className="table-wrap">
              <table className="data-table">
                <thead><tr><th>Provider</th><th>Auth Type</th><th>Status</th></tr></thead>
                <tbody>
                  {providers.length === 0 ? <tr><td colSpan={3} className="hint">Loading…</td></tr> : providers.map(p => (
                    <tr key={p.id}>
                      <td><code>{p.id}</code> {p.displayName && <span className="hint">— {p.displayName}</span>}</td>
                      <td><code>{p.authType}</code></td>
                      <td>{p.implemented ? <span style={{ color: 'var(--green)', fontWeight: 600 }}>IMPLEMENTED</span> : <span style={{ color: 'var(--red)' }}>Not implemented</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <h3 style={{ fontSize: 12, textTransform: 'uppercase', color: 'var(--muted)', margin: '16px 0 6px' }}>Generic Credential Presets</h3>
            <div className="table-wrap">
              <table className="data-table">
                <thead><tr><th>ID</th><th>Display Name</th><th>Provider</th><th>Status</th></tr></thead>
                <tbody>
                  {predefined.length === 0 ? <tr><td colSpan={4} className="hint">Loading…</td></tr> : predefined.map(p => (
                    <tr key={p.id}>
                      <td><code>{p.id}</code></td>
                      <td>{p.displayName}</td>
                      <td><code>{p.provider}</code></td>
                      <td>{p.implemented ? <span style={{ color: 'var(--green)', fontWeight: 600 }}>IMPLEMENTED</span> : <span style={{ color: 'var(--amber)' }}>REGISTERED / NOT IMPLEMENTED</span>}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <p className="hint" style={{ marginTop: 8, fontSize: 11 }}>Adding a provider requires: 1) credential definition 2) credential schema 3) authentication provider 4) registration 5) tests. HTTP Request discovers it via registry.</p>
          </div>
        )}
      </section>

      <section id="new-credential-section" className="card" style={{ marginTop: 24 }}>
        <h2 style={{ fontSize: 14, margin: '0 0 12px' }}>New credential</h2>

        <div id="credential-type-select-wrap" style={{ marginBottom: 16 }}>
          <label style={{ display: 'block', marginBottom: 6, fontWeight: 600, fontSize: 13 }}>Select Service / Type</label>
          <SearchableSelect
            value={form.type}
            onChange={val => {
              if (val === 'llm') {
                setLlmModalData(null)
                setLlmModalOpen(true)
                return
              }
              const selectedType = types.find(t => t.type === val)
              setSfManualMode(false)
              setForm(prev => ({
                ...prev,
                type: val,
                name: nextCredentialName(prev, types.find(t => t.type === prev.type), selectedType),
                data: defaultsFromSchema(selectedType?.parameters_schema),
              }))
            }}
            options={types.map(t => {
              const authMethod = t.auth_method || 'API Key'
              const isPending = t.implemented === false || t.status === 'coming_soon'
              return {
                value: t.type,
                label: `${t.name} — ${authMethod} (${isPending ? 'Coming Soon' : 'Available'})`,
                disabled: isPending,
                disabledReason: isPending ? 'Connector unavailable — implementation pending.' : undefined,
                hint: t.description || undefined,
              }
            })}
            placeholder="Search or select credential type…"
          />
          {form.type && (types.find(t => t.type === form.type)?.implemented === false || types.find(t => t.type === form.type)?.status === 'coming_soon') && (
            <div className="banner-inline err" style={{ marginTop: 6 }}>Connector unavailable — implementation pending.</div>
          )}
        </div>

        {form.type && types.find(t => t.type === form.type)?.supports_end_user && (
          <label style={{ display: 'flex', alignItems: 'center', gap: 8, marginTop: 4 }}>
            <input
              type="checkbox"
              checked={Boolean(form.is_template)}
              onChange={e => setForm({ ...form, is_template: e.target.checked })}
            />
            End-user credential template
            <span className="hint" style={{ fontSize: 11 }}>
              Each person connects their own account; app config is shared, tokens are private.
            </span>
          </label>
        )}

        {form.type === 'salesforce' && !form.is_template && !sfManualMode ? (
          <div className="card" style={{ padding: '20px', background: 'var(--panel-2)', borderRadius: 12, border: '1px solid var(--border-strong)', marginTop: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14, flexWrap: 'wrap', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div style={{ width: 38, height: 38, borderRadius: 10, background: 'rgba(0, 161, 224, 0.12)', border: '1px solid rgba(0, 161, 224, 0.3)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <NodeIcon type="salesforce" size={32} />
                </div>
                <div>
                  <div style={{ fontSize: 15, fontWeight: 600, color: 'var(--text)' }}>
                    Salesforce CRM
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                    OAuth 2.0 Web Server Flow with PKCE
                  </div>
                </div>
              </div>
              <span className="badge" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#6ee7b7', borderColor: 'rgba(16, 185, 129, 0.3)', fontSize: 11 }}>
                Connected App
              </span>
            </div>

            <p className="hint" style={{ margin: '0 0 16px', fontSize: 13, lineHeight: 1.5 }}>
              Authenticate securely with Salesforce. You can connect using Flowsmith's pre-configured authorization or configure a custom Connected App with your own Consumer Key and Secret.
            </p>

            {credentials.filter(c => c.type === 'salesforce').length > 0 && (
              <div style={{ margin: '0 0 16px', padding: '12px 14px', background: 'var(--panel)', borderRadius: 8, border: '1px solid var(--border)' }}>
                <div className="hint" style={{ fontSize: 12, marginBottom: 8, color: 'var(--text-secondary)' }}>
                  Connected Salesforce accounts:
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {credentials.filter(c => c.type === 'salesforce').map(acc => (
                    <span
                      key={acc.id}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 12px',
                        borderRadius: 8,
                        background: 'var(--panel-2)',
                        fontSize: 12,
                        border: '1px solid var(--border-strong)',
                        color: 'var(--text)'
                      }}
                    >
                      <span className="dot" style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981' }} />
                      <strong>{acc.name}</strong>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#38bdf8', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => {
                          setSfModalData(acc)
                          setSfModalOpen(true)
                        }}
                        title="Configure Connected App settings"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="3" />
                          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                        </svg>
                        Settings
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#f87171', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setLogoutTarget(acc)}
                        title="Disconnect and revoke access"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                          <polyline points="16 17 21 12 16 7" />
                          <line x1="21" y1="12" x2="9" y2="12" />
                        </svg>
                        Disconnect
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  setSfModalData(null)
                  setSfModalOpen(true)
                }}
                style={{ padding: '9px 20px', fontSize: 13, fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
                Configure Connected App / Connect
              </button>
              <button
                type="button"
                className="ghost"
                onClick={() => setSfManualMode(true)}
                style={{ padding: '9px 16px', fontSize: 13 }}
                title="Enter Salesforce credentials manually (OAuth2 or JWT bearer flow)"
              >
                Manual / JWT credentials
              </button>
              {credentials.some(c => c.type === 'salesforce') && (
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    setSfModalData(null)
                    setSfModalOpen(true)
                  }}
                  style={{ padding: '9px 16px', fontSize: 13 }}
                >
                  + Connect Another Account
                </button>
              )}
            </div>
          </div>
        ) : form.type === 'hubspot' && !form.is_template ? (
          <div className="card" style={{ padding: '20px', background: 'var(--panel-2)', borderRadius: 12, border: '1px solid var(--border-strong)', marginTop: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14, flexWrap: 'wrap', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div style={{ width: 38, height: 38, borderRadius: 10, background: 'rgba(255, 122, 89, 0.12)', border: '1px solid rgba(255, 122, 89, 0.3)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <NodeIcon type="hubspot" size={32} />
                </div>
                <div>
                  <div style={{ fontSize: 15, fontWeight: 600, color: 'var(--text)' }}>
                    HubSpot CRM
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                    OAuth 2.0 Web Server Flow &amp; Service Keys
                  </div>
                </div>
              </div>
              <span className="badge" style={{ background: 'rgba(255, 122, 89, 0.15)', color: '#ff7a59', borderColor: 'rgba(255, 122, 89, 0.3)', fontSize: 11 }}>
                CRM Integration
              </span>
            </div>

            <p className="hint" style={{ margin: '0 0 16px', fontSize: 13, lineHeight: 1.5 }}>
              Authenticate securely with HubSpot. Connect via standard OAuth 2.0 using a custom HubSpot Developer App, or use a service key (private app token) for a single portal.
            </p>

            {credentials.filter(c => c.type === 'hubspot').length > 0 && (
              <div style={{ margin: '0 0 16px', padding: '12px 14px', background: 'var(--panel)', borderRadius: 8, border: '1px solid var(--border)' }}>
                <div className="hint" style={{ fontSize: 12, marginBottom: 8, color: 'var(--text-secondary)' }}>
                  Connected HubSpot accounts:
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {credentials.filter(c => c.type === 'hubspot').map(acc => (
                    <span
                      key={acc.id}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 12px',
                        borderRadius: 8,
                        background: 'var(--panel-2)',
                        fontSize: 12,
                        border: '1px solid var(--border-strong)',
                        color: 'var(--text)'
                      }}
                    >
                      <span className="dot" style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981' }} />
                      <strong>{acc.name}</strong>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#ff7a59', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => {
                          openHubSpotModal(acc)
                        }}
                        title="Configure HubSpot App / Token settings"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="3" />
                          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                        </svg>
                        Settings
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#f87171', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setLogoutTarget(acc)}
                        title="Disconnect and revoke access"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                          <polyline points="16 17 21 12 16 7" />
                          <line x1="21" y1="12" x2="9" y2="12" />
                        </svg>
                        Disconnect
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  openHubSpotModal(null)
                }}
                style={{ padding: '9px 20px', fontSize: 13, fontWeight: 600, background: '#ff7a59', borderColor: '#ff7a59', display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
                Configure HubSpot App / Connect
              </button>
              <button
                type="button"
                className="ghost"
                onClick={() => openHubSpotModal(null, 'guide')}
                style={{ padding: '9px 16px', fontSize: 13 }}
                title="Open the researched HubSpot OAuth and service-key setup guide"
              >
                Setup guide
              </button>
              {credentials.some(c => c.type === 'hubspot') && (
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    openHubSpotModal(null)
                  }}
                  style={{ padding: '9px 16px', fontSize: 13 }}
                >
                  + Connect Another Account
                </button>
              )}
            </div>
          </div>
        ) : isGoogleManagedOAuth(form.type) && !form.is_template ? (
          <div className="card" style={{ padding: '20px', background: 'var(--panel-2)', borderRadius: 12, border: '1px solid var(--border-strong)', marginTop: 12 }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 14, flexWrap: 'wrap', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div style={{ width: 38, height: 38, borderRadius: 10, background: 'rgba(66, 133, 244, 0.12)', border: '1px solid rgba(66, 133, 244, 0.3)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <NodeIcon type={form.type} size={32} />
                </div>
                <div>
                  <div style={{ fontSize: 15, fontWeight: 600, color: 'var(--text)', textTransform: 'capitalize' }}>
                    {form.type.replace(/_/g, ' ')}
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                    Google Cloud Platform OAuth 2.0 (Offline Access)
                  </div>
                </div>
              </div>
              <span className="badge" style={{ background: 'rgba(66, 133, 244, 0.15)', color: '#60a5fa', borderColor: 'rgba(66, 133, 244, 0.3)', fontSize: 11 }}>
                Google Workspace
              </span>
            </div>

            <p className="hint" style={{ margin: '0 0 16px', fontSize: 13, lineHeight: 1.5 }}>
              Connect your Google account securely. Flowsmith uses your Google Cloud OAuth Client ID &amp; Secret to request offline refresh tokens for automated workflow runs.
            </p>

            {credentials.filter(c => c.type === form.type).length > 0 && (
              <div style={{ margin: '0 0 16px', padding: '12px 14px', background: 'var(--panel)', borderRadius: 8, border: '1px solid var(--border)' }}>
                <div className="hint" style={{ fontSize: 12, marginBottom: 8, color: 'var(--text-secondary)' }}>
                  Connected accounts:
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {credentials.filter(c => c.type === form.type).map(acc => (
                    <span
                      key={acc.id}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 12px',
                        borderRadius: 8,
                        background: 'var(--panel-2)',
                        fontSize: 12,
                        border: '1px solid var(--border-strong)',
                        color: 'var(--text)'
                      }}
                    >
                      <span className="dot" style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981' }} />
                      <strong>{acc.name}</strong>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#60a5fa', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => {
                          setGoogleModalService(form.type)
                          setGoogleModalData(acc)
                          setGoogleModalOpen(true)
                        }}
                        title="Configure Google App settings"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="3" />
                          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                        </svg>
                        Settings
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#f87171', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setLogoutTarget(acc)}
                        title="Disconnect and revoke access"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                          <polyline points="16 17 21 12 16 7" />
                          <line x1="21" y1="12" x2="9" y2="12" />
                        </svg>
                        Disconnect
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  setGoogleModalService(form.type)
                  setGoogleModalData(null)
                  setGoogleModalOpen(true)
                }}
                style={{ padding: '9px 20px', fontSize: 13, fontWeight: 600, background: '#3b82f6', borderColor: '#3b82f6', display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
                Configure Google App / Connect
              </button>
              {credentials.some(c => c.type === form.type) && (
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    setGoogleModalService(form.type)
                    setGoogleModalData(null)
                    setGoogleModalOpen(true)
                  }}
                  style={{ padding: '9px 16px', fontSize: 13 }}
                >
                  + Connect Another Account
                </button>
              )}
            </div>
          </div>
        ) : form.type === 'dynamics_crm' && !form.is_template ? (
          <div className="card" style={{ padding: 24, marginBottom: 24, background: 'var(--panel-2)', border: '1px solid var(--border-strong)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 16 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
                <div style={{ width: 42, height: 42, borderRadius: 10, background: 'rgba(0, 120, 212, 0.15)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <NodeIcon type="dynamics_crm" size={32} />
                </div>
                <div>
                  <div style={{ fontSize: 16, fontWeight: 600, color: 'var(--text)' }}>
                    Microsoft Dynamics 365 (Dataverse)
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                    Microsoft Entra ID OAuth 2.0 &amp; Service Principal Integration
                  </div>
                </div>
              </div>
              <span className="badge" style={{ background: 'rgba(0, 120, 212, 0.15)', color: '#38bdf8', borderColor: 'rgba(0, 120, 212, 0.3)', fontSize: 11 }}>
                CRM &amp; Dataverse
              </span>
            </div>

            <p className="hint" style={{ margin: '0 0 16px', fontSize: 13, lineHeight: 1.5 }}>
              Authenticate securely with Microsoft Dynamics 365. Connect via standard 1-Click OAuth 2.0 PKCE with your Microsoft Entra ID account, or configure a Server-to-Server Service Principal for background daemon workflows.
            </p>

            {credentials.filter(c => c.type === 'dynamics_crm').length > 0 && (
              <div style={{ margin: '0 0 16px', padding: '12px 14px', background: 'var(--panel)', borderRadius: 8, border: '1px solid var(--border)' }}>
                <div className="hint" style={{ fontSize: 12, marginBottom: 8, color: 'var(--text-secondary)' }}>
                  Connected accounts:
                </div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {credentials.filter(c => c.type === 'dynamics_crm').map(acc => (
                    <span
                      key={acc.id}
                      style={{
                        display: 'inline-flex',
                        alignItems: 'center',
                        gap: 8,
                        padding: '6px 12px',
                        borderRadius: 8,
                        background: 'var(--panel-2)',
                        fontSize: 12,
                        border: '1px solid var(--border-strong)',
                        color: 'var(--text)'
                      }}
                    >
                      <span className="dot" style={{ width: 7, height: 7, borderRadius: '50%', background: '#10b981' }} />
                      <strong>{acc.name}</strong>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#0078d4', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => {
                          setDynModalData(acc)
                          setDynModalOpen(true)
                        }}
                        title="Configure Dynamics 365 settings"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="3" />
                          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                        </svg>
                        Settings
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '2px 6px', fontSize: 11, color: '#f87171', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setLogoutTarget(acc)}
                        title="Disconnect and revoke access"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                          <polyline points="16 17 21 12 16 7" />
                          <line x1="21" y1="12" x2="9" y2="12" />
                        </svg>
                        Disconnect
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
              <button
                type="button"
                className="primary"
                onClick={() => {
                  setDynModalData(null)
                  setDynModalOpen(true)
                }}
                style={{ padding: '9px 20px', fontSize: 13, fontWeight: 600, background: '#0078d4', borderColor: '#0078d4', display: 'inline-flex', alignItems: 'center', gap: 6 }}
              >
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                  <circle cx="12" cy="12" r="3" />
                  <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
                </svg>
                Configure Dynamics 365 / Connect
              </button>
              {credentials.some(c => c.type === 'dynamics_crm') && (
                <button
                  type="button"
                  className="ghost"
                  onClick={() => {
                    setDynModalData(null)
                    setDynModalOpen(true)
                  }}
                  style={{ padding: '9px 16px', fontSize: 13 }}
                >
                  + Connect Another Account
                </button>
              )}
            </div>
          </div>
        ) : isOAuthType && !form.is_template && !(form.type === 'salesforce' && sfManualMode) ? (
          <div className="sf-connect-box" style={{ padding: '18px', background: 'rgba(255, 255, 255, 0.02)', borderRadius: 8, border: '1px solid rgba(255, 255, 255, 0.08)' }}>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8, flexWrap: 'wrap', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <strong style={{ textTransform: 'capitalize', fontSize: 15 }}>
                  {form.type.replace(/_/g, ' ')}
                </strong>
                <span className="badge" style={{ background: 'rgba(56, 189, 248, 0.12)', color: '#38bdf8', borderColor: 'rgba(56, 189, 248, 0.25)', fontSize: 11 }}>
                  OAuth 2.0
                </span>
              </div>
              {credentials.filter(c => c.type === form.type).length > 0 && (
                <span className="badge" style={{ background: 'rgba(16, 185, 129, 0.15)', color: '#34d399', borderColor: 'rgba(16, 185, 129, 0.3)', display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                  <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="20 6 9 17 4 12" />
                  </svg>
                  {credentials.filter(c => c.type === form.type).length} account{credentials.filter(c => c.type === form.type).length > 1 ? 's' : ''} connected
                </span>
              )}
            </div>

            <p className="hint" style={{ margin: '4px 0 12px', fontSize: 13, lineHeight: 1.5 }}>
              Authenticate securely with {form.type.replace(/_/g, ' ')} using the standard login popup. Flowsmith stores encrypted access tokens and automatically refreshes them.
            </p>

            {credentials.filter(c => c.type === form.type).length > 0 && (
              <div style={{ margin: '8px 0 14px', padding: '10px 12px', background: 'rgba(255, 255, 255, 0.03)', borderRadius: 6, border: '1px solid rgba(255, 255, 255, 0.06)' }}>
                <div className="hint" style={{ fontSize: 12, marginBottom: 6 }}>Connected accounts (available to workflows):</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                  {credentials.filter(c => c.type === form.type).map(acc => (
                    <span key={acc.id} style={{ display: 'inline-flex', alignItems: 'center', gap: 8, padding: '4px 10px', borderRadius: 6, background: 'rgba(255,255,255,0.06)', fontSize: 12, border: '1px solid rgba(255,255,255,0.08)' }}>
                      <span className="dot" style={{ width: 6, height: 6, borderRadius: '50%', background: '#34d399' }} />
                      <strong>{acc.name}</strong>
                      <button
                        type="button"
                        className="ghost small"
                        style={{ padding: '0 4px', fontSize: 11, color: '#f87171', display: 'inline-flex', alignItems: 'center', gap: 4 }}
                        onClick={() => setLogoutTarget(acc)}
                        title="Disconnect and revoke this account"
                      >
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
                          <polyline points="16 17 21 12 16 7" />
                          <line x1="21" y1="12" x2="9" y2="12" />
                        </svg>
                        Disconnect
                      </button>
                    </span>
                  ))}
                </div>
              </div>
            )}

            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginTop: 12 }}>
              <button
                className="primary"
                type="button"
                onClick={() => handleOAuth(form.type)}
                disabled={!!oauthBusy || !form.type}
                style={{ padding: '8px 18px', fontSize: 13, fontWeight: 600 }}
              >
                {oauthBusy ? 'Connecting…' : (credentials.some(c => c.type === form.type) ? `+ Connect another ${form.type.replace(/_/g, ' ')} account` : `Connect ${form.type.replace(/_/g, ' ')}`)}
              </button>
            </div>
            {fallbackUrl && (
              <div style={{ marginTop: 8, wordBreak: 'break-all' }}>
                <p className="hint">If the popup didn't open, copy this link:</p>
                <a href={fallbackUrl} target="_blank" rel="noreferrer" className="linklike" style={{ fontSize: 11 }}>{fallbackUrl.slice(0,80)}…</a>
                <button type="button" className="ghost small" onClick={() => navigator.clipboard.writeText(fallbackUrl)} style={{ marginLeft: 6 }}>Copy</button>
              </div>
            )}
          </div>
        ) : (
          <form onSubmit={handleCreate} className="cred-form">
            {form.type === 'salesforce' && sfManualMode && !form.is_template && (
              <button
                type="button"
                className="ghost small"
                style={{ alignSelf: 'flex-start', fontSize: 11 }}
                onClick={() => setSfManualMode(false)}
              >
                ← Back to Connect Salesforce
              </button>
            )}
            <label>
              Name
              <input
                value={form.name}
                onChange={e => setForm({ ...form, name: e.target.value })}
                required
                placeholder="e.g. My Database Connection"
              />
              {form.type && !form.name.trim() && (
                <span style={{ color: 'var(--amber, #f59e0b)', fontSize: 11, display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 3 }}>
                  <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M10.29 3.86L1.82 18a2 2 0 0 0 1.71 3h16.94a2 2 0 0 0 1.71-3L13.71 3.86a2 2 0 0 0-3.42 0z" />
                    <line x1="12" y1="9" x2="12" y2="13" />
                    <line x1="12" y1="17" x2="12.01" y2="17" />
                  </svg>
                  Name is required — please enter a name above to enable saving.
                </span>
              )}
            </label>
            <label>
              Owner
              <select
                className="glass-select"
                value={form.owner_scope}
                onChange={e => setForm({ ...form, owner_scope: e.target.value, workspace_id: e.target.value === 'user' ? '' : form.workspace_id })}
              >
                <option value="user">Personal (only you)</option>
                <option value="workspace">Shared workspace credential</option>
              </select>
            </label>
            {form.owner_scope === 'workspace' && (
              <label>
                Workspace
                <select
                  className="glass-select"
                  value={form.workspace_id}
                  onChange={e => setForm({ ...form, workspace_id: e.target.value })}
                  required
                >
                  <option value="">Choose a workspace</option>
                  {workspaces.map(ws => <option key={ws.id} value={ws.id}>{ws.name}</option>)}
                </select>
              </label>
            )}
            {form.is_template && (
              <p className="hint" style={{ fontSize: 11, margin: '0 0 4px' }}>
                Store app configuration only. Each person connects their own account; do not paste access or refresh tokens.
              </p>
            )}
            <CredentialSetupGuide credentialType={selectedTypeMeta} />
            {form.is_template && (
              <>
                {[
                  { key: 'client_id', label: 'Client ID', placeholder: 'OAuth app client ID' },
                  { key: 'client_secret', label: 'Client Secret', placeholder: 'OAuth app client secret', secret: true },
                  { key: 'login_url', label: 'Login URL (optional)', placeholder: 'https://login.salesforce.com' },
                  { key: 'instance_url', label: 'Instance URL (optional)', placeholder: 'https://org.crm.dynamics.com' },
                  { key: 'tenant_id', label: 'Tenant ID (optional)', placeholder: 'Azure tenant GUID' },
                  { key: 'host', label: 'Host (optional)', placeholder: 'tenant host for host-based connectors' },
                ].map((item) => (
                  <label key={item.key}>
                    {item.label}
                    <input
                      type={item.secret ? 'password' : 'text'}
                      value={form.data[item.key] ?? ''}
                      placeholder={item.placeholder}
                      onChange={e => setForm({ ...form, data: { ...form.data, [item.key]: e.target.value } })}
                    />
                  </label>
                ))}
              </>
            )}
            {!form.is_template && schema && Object.entries(schema.properties || {}).map(([key, prop]) => {
              const isConnStr = ['dsn','uri','connection_string','connectionString'].includes(key) || (prop.description && prop.description.toLowerCase().includes('connection string'))
              const widget = selectedUi.field_widgets?.[key]
              const isBoolean = widget === 'boolean' || prop.type === 'boolean'
              const isEpoch = widget === 'epoch'
              if (form.is_template && ['refresh_token', 'access_token', 'private_token', 'username', 'password', 'api_key'].includes(key)) {
                return null
              }
              return (
              <label key={key}>
                {prop.title || key}
                {prop.description && (
                  <span className="muted">
                    {' — '}{prop.description}
                    {key === 'base_url' && form.type === 'llm' && (
                      <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4, marginTop: 2, color: '#38bdf8' }}>
                        <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <circle cx="12" cy="12" r="10" />
                          <line x1="12" y1="16" x2="12" y2="12" />
                          <line x1="12" y1="8" x2="12.01" y2="8" />
                        </svg>
                        Reference URL for OpenRouter: <code>https://openrouter.ai/api/v1</code>
                      </span>
                    )}
                  </span>
                )}
                {isBoolean ? (
                  <input type="checkbox" checked={Boolean(form.data[key])} onChange={e => setForm({ ...form, data: { ...form.data, [key]: e.target.checked } })} />
                ) : (
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <input style={{ flex: 1 }} type={secretFields.has(key) ? 'password' : (isEpoch || prop.type === 'number' || prop.type === 'integer') ? 'number' : 'text'} step={isEpoch ? 1 : undefined} value={form.data[key] ?? ''} onChange={e => setForm({ ...form, data: { ...form.data, [key]: (isEpoch || prop.type === 'number' || prop.type === 'integer') ? Number(e.target.value) : e.target.value } })} />
                    {isConnStr && form.data[key] && (
                      <button type="button" className="ghost small" onClick={() => setForm({ ...form, data: { ...form.data, [key]: '' } })} title="Clear connection string" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                        <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <polyline points="3 6 5 6 21 6" />
                          <path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2" />
                        </svg>
                        Clear
                      </button>
                    )}
                  </div>
                )}
              </label>
              )
            })}
            <p className="hint" style={{ fontSize: 11, margin: '4px 0 0' }}>
              Tip: paste <code>{'${secret:ENV_NAME}'}</code> or <code>{'${secret:file/name}'}</code> instead of a secret to keep it in your deployment vault or mounted secret file.
            </p>
            <button
              className="primary"
              type="submit"
              disabled={busy || !form.type || (form.owner_scope === 'workspace' && !form.workspace_id)}
              title={!form.name.trim() ? 'Please enter a name for this credential' : ''}
              style={{ marginTop: 8 }}
            >
              {busy ? 'Saving…' : 'Save credential'}
            </button>
          </form>
        )}
      </section>

      {endUserTarget && (
        <div className="modal-overlay" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setEndUserTarget(null) }}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="end-user-connections-title" style={{ maxWidth: 560, width: '100%' }}>
            <div className="modal-header">
              <div>
                <h2 id="end-user-connections-title" style={{ margin: 0 }}>End-user connections</h2>
                <p className="hint" style={{ margin: '4px 0 0' }}>{endUserTarget.name}</p>
              </div>
              <button type="button" className="ghost" onClick={() => setEndUserTarget(null)} aria-label="Close end-user connections">✕</button>
            </div>
            <div className="modal-body" style={{ display: 'grid', gap: 8 }}>
              {endUserBusy ? (
                <p className="hint">Loading…</p>
              ) : endUserRows.length === 0 ? (
                <p className="hint">No user has connected their account yet.</p>
              ) : (
                endUserRows.map((row) => (
                  <div key={row.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, padding: '8px 10px', border: '1px solid var(--border)', borderRadius: 8 }}>
                    <div>
                      <strong>{row.email || `User ${row.user_id}`}</strong>
                      <div className="hint" style={{ fontSize: 11 }}>{row.created_at ? new Date(row.created_at).toLocaleString() : ''}</div>
                    </div>
                    <button type="button" className="ghost small" onClick={() => handleRemoveEndUserConnection(row.id)} disabled={endUserBusy}>
                      Remove
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>
      )}

      {shareTarget && (
        <div className="modal-overlay" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) setShareTarget(null) }}>
          <div className="modal" role="dialog" aria-modal="true" aria-labelledby="credential-share-title" style={{ maxWidth: 560, width: '100%' }}>
            <div className="modal-header">
              <div>
                <h2 id="credential-share-title" style={{ margin: 0 }}>Share credential</h2>
                <p className="hint" style={{ margin: '4px 0 0' }}>{shareTarget.name} · {shareTarget.type}</p>
              </div>
              <button type="button" className="ghost" onClick={() => setShareTarget(null)} aria-label="Close share dialog">✕</button>
            </div>
            <div className="modal-body">
              <form onSubmit={handleAddShare} style={{ display: 'grid', gap: 10, marginBottom: 18 }}>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input type="radio" name="share-kind" checked={shareKind === 'workspace'} onChange={() => setShareKind('workspace')} />
                    Workspace
                  </label>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input type="radio" name="share-kind" checked={shareKind === 'user'} onChange={() => setShareKind('user')} />
                    Person
                  </label>
                </div>
                {shareKind === 'workspace' ? (
                  <label>
                    Workspace
                    <select className="glass-select" value={shareWorkspaceId} onChange={e => setShareWorkspaceId(e.target.value)} required>
                      <option value="">Choose a workspace</option>
                      {shareOptions.workspaces.map(ws => <option key={ws.id} value={ws.id}>{ws.name}</option>)}
                    </select>
                  </label>
                ) : (
                  <label>
                    Person
                    <select className="glass-select" value={shareUserId} onChange={e => setShareUserId(e.target.value)} required>
                      <option value="">Choose a person</option>
                      {shareOptions.users.map(u => <option key={u.id} value={u.id}>{u.email}</option>)}
                    </select>
                  </label>
                )}
                <label>
                  Permission
                  <select className="glass-select" value={sharePermission} onChange={e => setSharePermission(e.target.value)}>
                    <option value="use">Can use (run workflows)</option>
                    <option value="manage">Can manage (edit, share, delete)</option>
                  </select>
                </label>
                <button className="primary" type="submit" disabled={shareBusy || (shareKind === 'workspace' ? !shareWorkspaceId : !shareUserId)}>
                  {shareBusy ? 'Saving…' : 'Add access'}
                </button>
              </form>

              <h3 style={{ fontSize: 13, margin: '0 0 8px' }}>People and workspaces with access</h3>
              {shareRows.length === 0 ? (
                <p className="hint">Only you can use this credential.</p>
              ) : (
                <div style={{ display: 'grid', gap: 8 }}>
                  {shareRows.map(row => (
                    <div key={row.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, padding: '8px 10px', border: '1px solid var(--border)', borderRadius: 8 }}>
                      <span style={{ minWidth: 0 }}>
                        <strong style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis' }}>{row.target || row.target_user_id || row.target_workspace_id}</strong>
                        <span className="hint" style={{ fontSize: 11 }}>{row.kind} · {row.permission === 'manage' ? 'Can manage' : 'Can use'}</span>
                      </span>
                      <button type="button" className="ghost small" onClick={() => handleRemoveShare(row.id)} disabled={shareBusy}>Remove</button>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      <ConfirmDialog open={Boolean(deleteTarget)} title={`Delete “${deleteTarget?.name}”?`} description={deleteTarget && ['database','postgres','mysql','redis','mongodb'].includes(deleteTarget.type) ? 'The connection string will be permanently deleted. Workflows using this connection will fail until updated.' : 'This credential will be disconnected. Workflows referencing it will fail until updated.'} confirmLabel={deleteTarget && ['database','postgres','mysql','redis','mongodb'].includes(deleteTarget.type) ? 'Delete connection string' : 'Delete'} variant="danger" onCancel={() => setDeleteTarget(null)} onConfirm={async () => { try { await remove(deleteTarget.id); setNotice(deleteTarget && ['database','postgres','mysql','redis','mongodb'].includes(deleteTarget.type) ? 'Connection string deleted.' : 'Deleted.'); } catch(e){ setError(e.message)} finally{ setDeleteTarget(null) } }} />

      <ConfirmDialog
        open={Boolean(logoutTarget)}
        title={`Disconnect "${logoutTarget?.name}"?`}
        description={`This will completely revoke the active OAuth session and tokens with ${logoutTarget?.type?.toUpperCase()} on their servers, and remove the connection from Flowsmith. Workflows using this account will stop working until reconnected.`}
        confirmLabel="Disconnect & Revoke"
        variant="danger"
        onCancel={() => setLogoutTarget(null)}
        onConfirm={async () => {
          const target = logoutTarget
          try {
            const res = await logout(target.id)
            setNotice(
              <span>
                {res?.message || `Disconnected and revoked ${target.name}.`}
                {res?.logout_url && (
                  <span style={{ marginLeft: 8 }}>
                    · <a
                        href={res.logout_url}
                        target="_blank"
                        rel="noreferrer"
                        style={{ color: '#60a5fa', textDecoration: 'underline', fontWeight: 600 }}
                      >
                        Sign out of {target.type === 'salesforce' ? 'Salesforce' : 'provider'} browser session ↗
                      </a>
                  </span>
                )}
              </span>
            )
            await load()
          } catch (e) {
            setError(e.message || 'Disconnect failed.')
          } finally {
            setLogoutTarget(null)
          }
        }}
      />

      <SalesforceOAuthModal
        isOpen={sfModalOpen}
        onClose={() => {
          setSfModalOpen(false)
          setSfModalData(null)
        }}
        initialData={sfModalData}
        onConnected={async () => {
          await load()
          setTimeout(() => { if (mountedRef.current) load() }, 400)
          setNotice('Salesforce account connected successfully.')
        }}
        onSave={async (saved) => {
          try {
            if (sfModalData?.id) {
              await api.updateCredentialConfig(sfModalData.id, {
                name: saved?.name,
                client_id: saved?.data?.client_id,
                client_secret: saved?.data?.client_secret,
                login_url: saved?.data?.login_url,
              })
              setNotice('Salesforce credential updated.')
            } else if (saved?.data?.client_id && saved?.data?.client_secret) {
              await api.saveOAuthConfig('salesforce', {
                client_id: saved.data.client_id,
                client_secret: saved.data.client_secret,
                login_url: saved.data.login_url,
              })
              setNotice('Salesforce Connected App saved.')
            }
            resetCredentialFilters()
            await load()
            setConfigRefreshKey(k => k + 1)
            setTimeout(() => { if (mountedRef.current) load() }, 400)
          } catch (err) {
            setError(err?.message || 'Failed to save Salesforce configuration.')
          }
        }}
      />

      <HubSpotOAuthModal
        isOpen={hsModalOpen}
        onClose={() => {
          setHsModalOpen(false)
          setHsModalData(null)
          setHsModalTab('connection')
        }}
        initialData={hsModalData}
        initialTab={hsModalTab}
        onConnected={async () => {
          await load()
          setTimeout(() => { if (mountedRef.current) load() }, 400)
          setNotice('HubSpot account connected successfully.')
        }}
        onSave={async (saved) => {
          try {
            if (saved?.data?.private_token) {
              if (hsModalData?.id) {
                await api.updateCredentialConfig(hsModalData.id, {
                  name: saved?.name,
                  private_token: saved.data.private_token,
                })
                setNotice('HubSpot credential updated.')
              } else {
                await api.createCredential({
                  name: saved.name,
                  type: 'hubspot',
                  data: { private_token: saved.data.private_token },
                })
                setNotice('HubSpot service key credential created.')
              }
            } else if (hsModalData?.id) {
              await api.updateCredentialConfig(hsModalData.id, {
                name: saved?.name,
                client_id: saved?.data?.client_id,
                client_secret: saved?.data?.client_secret,
              })
              setNotice('HubSpot credential updated.')
            } else if (saved?.data?.client_id && saved?.data?.client_secret) {
              await api.saveOAuthConfig('hubspot', {
                client_id: saved.data.client_id,
                client_secret: saved.data.client_secret,
              })
              setNotice('HubSpot Developer App saved.')
            }
            resetCredentialFilters()
            await load()
            setConfigRefreshKey(k => k + 1)
            setTimeout(() => { if (mountedRef.current) load() }, 400)
          } catch (err) {
            setError(err?.message || 'Failed to save HubSpot configuration.')
          }
        }}
      />

      <GoogleOAuthModal
        isOpen={googleModalOpen}
        serviceType={googleModalService}
        onClose={() => {
          setGoogleModalOpen(false)
          setGoogleModalData(null)
        }}
        initialData={googleModalData}
        onConnected={async () => {
          await load()
          setTimeout(() => { if (mountedRef.current) load() }, 400)
          setNotice('Google account connected successfully.')
        }}
        onSave={async (saved) => {
          try {
            if (googleModalData?.id) {
              await api.updateCredentialConfig(googleModalData.id, {
                name: saved?.name,
                client_id: saved?.data?.client_id,
                client_secret: saved?.data?.client_secret,
              })
              setNotice('Google credential updated.')
            } else if (saved?.data?.client_id && saved?.data?.client_secret) {
              await api.saveOAuthConfig(googleModalService || 'google', {
                client_id: saved.data.client_id,
                client_secret: saved.data.client_secret,
              })
              setNotice('Google Cloud App saved for all Google services.')
            }
            resetCredentialFilters()
            await load()
            setConfigRefreshKey(k => k + 1)
            setTimeout(() => { if (mountedRef.current) load() }, 400)
          } catch (err) {
            setError(err?.message || 'Failed to save Google configuration.')
          }
        }}
      />

      <DynamicsCrmOAuthModal
        isOpen={dynModalOpen}
        onClose={() => {
          setDynModalOpen(false)
          setDynModalData(null)
        }}
        initialData={dynModalData}
        onConnected={async () => {
          await load()
          setTimeout(() => { if (mountedRef.current) load() }, 400)
          setNotice('Microsoft Dynamics 365 account connected successfully.')
        }}
        onSave={async (saved) => {
          try {
            if (dynModalData?.id) {
              await api.updateCredentialConfig(dynModalData.id, {
                name: saved?.name,
                client_id: saved?.data?.client_id,
                client_secret: saved?.data?.client_secret,
                instance_url: saved?.data?.instance_url,
                tenant_id: saved?.data?.tenant_id,
              })
              setNotice('Microsoft Dynamics 365 credential updated.')
            } else if (saved?.data?.auth_type === 'client_credentials') {
              await api.createCredential({
                name: saved.name,
                type: 'dynamics_crm',
                data: saved.data,
              })
              setNotice('Microsoft Dynamics 365 Service Principal credential created.')
            } else if (saved?.data?.client_id && saved?.data?.client_secret) {
              await api.saveOAuthConfig('dynamics_crm', {
                client_id: saved.data.client_id,
                client_secret: saved.data.client_secret,
                login_url: saved.data.instance_url,
              })
              setNotice('Microsoft Dynamics 365 App configuration saved.')
            }
            resetCredentialFilters()
            await load()
            setConfigRefreshKey(k => k + 1)
          } catch (err) {
            setError(err?.message || 'Failed to save Microsoft Dynamics 365 configuration.')
          }
        }}
      />

      <LLMCredentialModal
        open={llmModalOpen}
        onClose={() => {
          setLlmModalOpen(false)
          setLlmModalData(null)
        }}
        initialData={llmModalData}
        onSuccess={async () => {
          resetCredentialFilters()
          await load()
          setNotice('LLM Provider Credential saved successfully.')
        }}
      />

      {editModalOpen && editTarget && (
        <div className="modal-overlay" onClick={() => setEditModalOpen(false)}>
          <div className="modal-content" onClick={e => e.stopPropagation()} style={{ maxWidth: 520, background: 'var(--panel)', border: '1px solid var(--border)', borderRadius: 12, padding: 24 }}>
            <h3 style={{ margin: '0 0 8px', fontSize: 16 }}>Edit Credential</h3>
            <p className="hint" style={{ margin: '0 0 16px', fontSize: 12 }}>
              Update display name or rotate secret keys without changing the credential ID. Workflows referencing this credential will continue to work seamlessly.
            </p>

            <div style={{ marginBottom: 14 }}>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Credential Name</label>
              <input
                className="input"
                style={{ width: '100%' }}
                value={editName}
                onChange={e => setEditName(e.target.value)}
                placeholder="Credential Name"
              />
            </div>

            <div style={{ marginBottom: 14 }}>
              <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>Connector / Type</label>
              <div style={{ fontSize: 13, color: 'var(--text-secondary)' }}>
                <code>{editTarget.type}</code> ({types.find(t => t.type === editTarget.type)?.name || editTarget.type})
              </div>
            </div>

            {(() => {
              const targetType = types.find(t => t.type === editTarget.type)
              const props = targetType?.parameters_schema?.properties || {}
              const secFields = new Set(targetType?.secret_fields || [])
              return Object.entries(props).map(([propKey, propVal]) => (
                <div key={propKey} style={{ marginBottom: 12 }}>
                  <label style={{ display: 'block', fontSize: 12, fontWeight: 600, marginBottom: 4 }}>
                    {propVal.title || propKey} {secFields.has(propKey) && (
                      <span style={{ color: '#f59e0b', fontSize: 10, display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                        <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <rect x="3" y="11" width="18" height="11" rx="2" ry="2" />
                          <path d="M7 11V7a5 5 0 0 1 10 0v4" />
                        </svg>
                        Secret
                      </span>
                    )}
                  </label>
                  <input
                    className="input"
                    style={{ width: '100%' }}
                    type={secFields.has(propKey) ? "password" : "text"}
                    value={editData[propKey] !== undefined ? editData[propKey] : ''}
                    placeholder={secFields.has(propKey) ? "•••••••• (leave blank to keep current)" : (propVal.description || '')}
                    onChange={e => setEditData(prev => ({ ...prev, [propKey]: e.target.value }))}
                  />
                </div>
              ))
            })()}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 10, marginTop: 20 }}>
              <button type="button" className="ghost" onClick={() => setEditModalOpen(false)}>Cancel</button>
              <button
                type="button"
                className="primary"
                disabled={editBusy || !editName.trim()}
                onClick={async () => {
                  setEditBusy(true)
                  setError(null)
                  try {
                    const filteredData = {}
                    for (const [k, v] of Object.entries(editData)) {
                      if (v !== '' && v !== null && v !== undefined) {
                        filteredData[k] = v
                      }
                    }
                    await api.updateCredential(editTarget.id, {
                      name: editName.trim(),
                      data: Object.keys(filteredData).length > 0 ? filteredData : undefined,
                    })
                    setNotice(`Credential '${editName}' updated and rotated successfully.`)
                    setEditModalOpen(false)
                    await load()
                  } catch (err) {
                    setError(err?.message || 'Failed to update credential.')
                  } finally {
                    setEditBusy(false)
                  }
                }}
              >
                {editBusy ? 'Saving…' : 'Save & Rotate'}
              </button>
            </div>
          </div>
        </div>
      )}

      {authSettingsModalOpen && authSettingsTarget && (
        <ConnectionAuthSettingsModal
          isOpen={authSettingsModalOpen}
          onClose={() => setAuthSettingsModalOpen(false)}
          credential={authSettingsTarget}
          canManage={canManageCredential(authSettingsTarget)}
          onReconnected={load}
          onTested={load}
        />
      )}
    </div>
  )
}

