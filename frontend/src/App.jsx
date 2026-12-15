import { Component, Suspense, lazy, useEffect, useState } from 'react'
import { BrowserRouter, Routes, Route, Navigate, Link, useLocation, useNavigate } from 'react-router-dom'
import Login from './components/Login'
import OAuthCallbackPage from './pages/OAuthCallbackPage'
import { api, getToken, setToken } from './api'

// Route code-splitting: heavy and secondary pages are lazy-loaded to keep the initial bundle light.
// The authenticated shell is split too, so the login page does not download
// the React Flow vendor chunk or sidebar/topbar modules.
const AppShell = lazy(() => import('./layout/AppShell'))
const OverviewPage = lazy(() => import('./pages/OverviewPage'))
const WorkflowsPage = lazy(() => import('./pages/WorkflowsPage'))
const CredentialsPage = lazy(() => import('./pages/CredentialsPage'))
const ConnectorToolsPage = lazy(() => import('./pages/ConnectorToolsPage'))
const SourceControlPage = lazy(() => import('./pages/SourceControlPage'))
const SecretVaultsPage = lazy(() => import('./pages/SecretVaultsPage'))
const TriggerSubscriptionsPage = lazy(() => import('./pages/TriggerSubscriptionsPage'))
const TriggerCenterPage = lazy(() => import('./pages/TriggerCenterPage'))
const ExecutionsPage = lazy(() => import('./pages/ExecutionsPage'))
const TemplatesPage = lazy(() => import('./pages/TemplatesPage'))
const VariablesPage = lazy(() => import('./pages/VariablesPage'))
const DataTablesPage = lazy(() => import('./pages/DataTablesPage'))
const ApprovalsPage = lazy(() => import('./pages/ApprovalsPage'))
const SharedPage = lazy(() => import('./pages/SharedPage'))
const SettingsPage = lazy(() => import('./pages/SettingsPage'))
const HelpPage = lazy(() => import('./pages/HelpPage'))
const MonitoringPage = lazy(() => import('./pages/MonitoringPage'))
const WorkflowEditorPage = lazy(() => import('./pages/WorkflowEditorPage'))
const ExecutionDetailPage = lazy(() => import('./pages/ExecutionDetailPage'))
const ExecutionTransactionsPage = lazy(() => import('./pages/ExecutionTransactionsPage'))
const ExecutionTransactionDetailPage = lazy(() => import('./pages/ExecutionTransactionDetailPage'))
const DataTableEditorPage = lazy(() => import('./pages/DataTableEditorPage'))
const KnowledgePage = lazy(() => import('./pages/KnowledgePage'))
const NodeEditorModal = lazy(() => import('./components/NodeEditorModal'))
const FormFillPage = lazy(() => import('./pages/FormFillPage'))
const ChatPage = lazy(() => import('./pages/ChatPage'))
const IntegrationsPage = lazy(() => import('./pages/IntegrationsPage'))
const AIPage = lazy(() => import('./pages/AIPage'))
const TenantsPage = lazy(() => import('./pages/TenantsPage'))
const StaffPage = lazy(() => import('./pages/StaffPage'))

function readStoredUser() {
  try {
    const raw = localStorage.getItem('flowsmith_user')
    return raw ? JSON.parse(raw) : null
  } catch {
    return null
  }
}

// Keep the tenant short code visible in the address bar for every tenant page.
function TenantQuerySync() {
  const location = useLocation()
  const navigate = useNavigate()
  useEffect(() => {
    const code = readStoredUser()?.tenant?.short_code
    if (!code) return
    const params = new URLSearchParams(location.search)
    if (params.get('tenant') === code) return
    params.set('tenant', code)
    navigate(
      { pathname: location.pathname, search: `?${params.toString()}` },
      { replace: true },
    )
  }, [location.pathname, location.search, navigate])
  return null
}

// Fallback for unknown routes
function NotFound() {
  return (
    <div className="page">
      <h1>Not found</h1>
      <p className="hint">The page you requested does not exist.</p>
      <Link to="/overview" className="ghost">Go to Overview</Link>
    </div>
  )
}

class ErrorBoundary extends Component {
  constructor(props) {
    super(props)
    this.state = { error: null }
  }
  static getDerivedStateFromError(error) {
    return { error }
  }
  componentDidCatch(error, info) {
    // Keep prod crashes visible but contained; details in console for diagnostics.
    console.error('UI crash contained:', error, info)
  }
  render() {
    if (this.state.error) {
      return (
        <div className="page" style={{ padding: '2rem', maxWidth: 800 }}>
          <h1 style={{ color: '#ef4444' }}>Something went wrong</h1>
          <p className="hint">The view crashed. Reload or go back to Overview.</p>
          {import.meta.env.DEV && (
            <div style={{ marginTop: '1rem', padding: '1rem', borderRadius: '8px', background: 'rgba(239, 68, 68, 0.1)', border: '1px solid rgba(239, 68, 68, 0.3)', color: '#fca5a5', fontFamily: 'monospace', fontSize: '13px', whiteSpace: 'pre-wrap', wordBreak: 'break-all' }}>
              <strong>{this.state.error?.name}: {this.state.error?.message}</strong>
              {this.state.error?.stack && (
                <div style={{ marginTop: '0.5rem', opacity: 0.8, maxHeight: 200, overflowY: 'auto' }}>
                  {this.state.error.stack}
                </div>
              )}
            </div>
          )}
          <div style={{ marginTop: '1.5rem', display: 'flex', gap: '0.75rem' }}>
            <button className="primary" onClick={() => { this.setState({ error: null }); window.location.reload() }}>Reload</button>
            <Link to="/overview" className="ghost">Go to Overview</Link>
          </div>
        </div>
      )
    }
    return this.props.children
  }
}

function AuthenticatedRoutes({ onLogout, user, userLoaded }) {
  const role = user?.role || ''
  const isStaff = role === 'staff'
  const isSuperadmin = role === 'superadmin'
  // A legacy personal-organization admin is not a tenant admin. Keep the
  // Staff page hidden unless the account actually belongs to a tenant.
  const isTenantAdmin = role === 'admin' && Boolean(user?.tenant)

  return (
    <>
      <Suspense fallback={<div className="page"><p className="hint">Loading…</p></div>}>
      <Routes>
        <Route element={<AppShell onLogout={onLogout} />}>
          <Route index element={<Navigate to="/overview" replace />} />
          <Route path="overview" element={<OverviewPage />} />
          <Route path="workflows" element={<WorkflowsPage />} />
          <Route path="workflows/:id" element={<WorkflowEditorPage />} />
          <Route path="integrations" element={<IntegrationsPage />} />

          {userLoaded && isStaff ? (
            <Route path="*" element={<Navigate to="/overview" replace />} />
          ) : !userLoaded ? (
            <Route path="*" element={<div className="page"><p className="hint">Loading workspace…</p></div>} />
          ) : (
            <>
              <Route path="credentials" element={<CredentialsPage />} />
              <Route path="connector-tools" element={<ConnectorToolsPage />} />
              <Route path="source-control" element={<SourceControlPage />} />
              <Route path="secret-vaults" element={<SecretVaultsPage />} />
              <Route path="trigger-center" element={<TriggerCenterPage />} />
              <Route path="trigger-subscriptions" element={<TriggerSubscriptionsPage />} />
              <Route path="executions" element={<ExecutionsPage />} />
              <Route path="executions/:id/transactions" element={<ExecutionTransactionsPage />} />
              <Route path="executions/:id/transactions/:txnId" element={<ExecutionTransactionDetailPage />} />
              <Route path="executions/:id" element={<ExecutionDetailPage />} />
              <Route path="templates" element={<TemplatesPage />} />
              <Route path="variables" element={<VariablesPage />} />
              <Route path="data-tables" element={<DataTablesPage />} />
              <Route path="data-tables/:tableId" element={<DataTableEditorPage />} />
              <Route path="knowledge" element={<KnowledgePage />} />
              <Route path="approvals" element={<ApprovalsPage />} />
              <Route path="shared" element={<SharedPage />} />
              <Route path="monitoring" element={<MonitoringPage />} />
              <Route path="notifications" element={<Navigate to="/monitoring?tab=alerts" replace />} />
              <Route path="alerts" element={<Navigate to="/monitoring?tab=alerts" replace />} />
              <Route path="monitoring/alerts" element={<Navigate to="/monitoring?tab=alerts" replace />} />
              <Route path="settings/notifications" element={<Navigate to="/settings" replace />} />
              <Route path="ai" element={<AIPage />} />
              <Route path="settings" element={<SettingsPage />} />
              <Route path="help" element={<HelpPage />} />
              <Route
                path="tenants"
                element={isSuperadmin ? <TenantsPage /> : <Navigate to="/overview" replace />}
              />
              <Route
                path="staff"
                element={isTenantAdmin ? <StaffPage /> : <Navigate to={isSuperadmin ? '/tenants' : '/overview'} replace />}
              />
              <Route path="*" element={<NotFound />} />
            </>
          )}
        </Route>
      </Routes>
      </Suspense>
      <Suspense fallback={null}>
        <NodeEditorModal />
      </Suspense>
    </>
  )
}

// Client-side token expiry pre-check (guarded decode: malformed tokens are
// left for the server to reject via 401 rather than crashing the app).
function tokenLooksExpired(token) {
  try {
    const payload = JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/')))
    if (typeof payload.exp !== 'number') return false
    // 30s skew allowance for clock differences.
    return payload.exp * 1000 <= Date.now() - 30000
  } catch {
    return false
  }
}

// Purge per-user client state on logout so a shared browser never shows
// the previous account's cached profile or pinned outputs.
function purgeUserStorage() {
  try {
    const prefixes = ['flowsmith_', 'op_pinned_', 'workflow_logs_']
    const doomed = []
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k && (prefixes.some((p) => k.startsWith(p)) || k === 'pinned_workflows')) doomed.push(k)
    }
    doomed.forEach((k) => localStorage.removeItem(k))
    for (let i = sessionStorage.length - 1; i >= 0; i--) {
      const k = sessionStorage.key(i)
      if (k && k.startsWith('op_view_')) sessionStorage.removeItem(k)
    }
  } catch {
    // storage unavailable — nothing to purge
  }
}

function handleOAuthPopup() {
  const params = new URLSearchParams(window.location.search)
  const legacyOk = params.get('salesforce_connected') === '1'
  const legacyFail = params.get('salesforce_connect_failed') === '1'
  const genericOk = params.get('oauth_connected') === '1'
  const genericFail = params.get('oauth_connect_failed') === '1'
  if (legacyOk || legacyFail || genericOk || genericFail) {
    const ok = legacyOk || genericOk
    const provider = params.get('provider') || 'salesforce'
    const error = ok ? null : params.get('error') || `${provider} authorization failed.`
    if (window.opener) {
      window.opener.postMessage(
        { source: legacyOk || legacyFail ? 'salesforce-oauth' : 'oauth', ok, error, provider },
        window.location.origin,
      )
      const clean = window.location.pathname
      window.history.replaceState({}, '', clean)
      window.close()
      return true
    }
  }
  return false
}

export default function App() {
  const [authed, setAuthed] = useState(Boolean(getToken()))
  const [user, setUser] = useState(() => readStoredUser())
  const [userLoaded, setUserLoaded] = useState(() => Boolean(readStoredUser()?.role) || !getToken())

  useEffect(() => {
    // Handle OAuth popup callback even when not authed (popup window has no token)
    if (handleOAuthPopup()) return
    function onExpired() {
      purgeUserStorage()
      setToken(null)
      setUser(null)
      setUserLoaded(false)
      setAuthed(false)
    }
    window.addEventListener('auth:expired', onExpired)

    // Validate stored token against the server on startup
    const token = getToken()
    if (token && tokenLooksExpired(token)) {
      // Expired locally: clear without a doomed round-trip.
      setToken(null)
      setUser(null)
      setAuthed(false)
    } else if (token) {
      api.getMe()
        .then((data) => {
          // Ignore a stale response if the session was cleared or replaced.
          if (getToken() !== token) return
          const u = data?.data || data
          if (u && (u.email || u.name)) {
            setUser(u)
            setUserLoaded(true)
            try {
              localStorage.setItem('flowsmith_user', JSON.stringify(u))
              window.dispatchEvent(new CustomEvent('flowsmith_user_updated', { detail: u }))
            } catch (err) { console.error('[flowsmith] App.jsx', err) }
          } else {
            setUserLoaded(true)
          }
        })
        .catch((err) => {
          if (getToken() === token && err.status === 401) {
            setToken(null)
            setUser(null)
            setUserLoaded(false)
            setAuthed(false)
          } else {
            setUserLoaded(true)
          }
        })
    }

    return () => window.removeEventListener('auth:expired', onExpired)
  }, [])

  return (
    <BrowserRouter>
      <ErrorBoundary>
      <TenantQuerySync />
      <Routes>
        <Route path="/oauth/callback" element={<OAuthCallbackPage />} />
        <Route path="/oauth/callback/:provider" element={<OAuthCallbackPage />} />
        <Route path="/forms/:slug" element={
          <Suspense fallback={<div className="page"><p className="hint">Loading…</p></div>}>
            <FormFillPage />
          </Suspense>
        } />
        <Route path="/chat/:slug" element={
          <Suspense fallback={<div className="page"><p className="hint">Loading…</p></div>}>
            <ChatPage />
          </Suspense>
        } />
        <Route
          path="*"
          element={
            !authed ? (
              <Login onAuthed={(result) => {
                setUser(result?.user || readStoredUser())
                setUserLoaded(true)
                setAuthed(true)
              }} />
            ) : (
              <AuthenticatedRoutes
                user={user}
                userLoaded={userLoaded}
                onLogout={() => {
                  purgeUserStorage()
                  setToken(null)
                  setUser(null)
                  setAuthed(false)
                  // A full navigation guarantees the logout lands on the
                  // clean login URL and drops any in-flight authenticated
                  // requests from the previous session.
                  window.location.replace('/')
                }}
              />
            )
          }
        />
      </Routes>
      </ErrorBoundary>
    </BrowserRouter>
  )
}
