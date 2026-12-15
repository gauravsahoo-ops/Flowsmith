import { useState, useEffect } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import { useBrandingStore } from '../stores/brandingStore'
import FlowsmithBrandMark from '../components/FlowsmithBrandMark'
import { getDynamicUser } from '../utils/userProfile'

function NavIcon({ name, size = 18 }) {
  switch (name) {
    case 'overview':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="3" width="7" height="7" rx="1.5" />
          <rect x="14" y="3" width="7" height="7" rx="1.5" />
          <rect x="14" y="14" width="7" height="7" rx="1.5" />
          <rect x="3" y="14" width="7" height="7" rx="1.5" />
        </svg>
      )
    case 'workflows':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" fill="currentColor" fillOpacity="0.15" />
        </svg>
      )
    case 'shared':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 12v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8" />
          <polyline points="16 6 12 2 8 6" />
          <line x1="12" y1="2" x2="12" y2="15" />
        </svg>
      )
    case 'credentials':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="m15.5 7.5 3 3L22 7l-3-3" />
          <circle cx="7.5" cy="16.5" r="4.5" />
          <line x1="10.5" y1="13.5" x2="17" y2="7" />
        </svg>
      )
    case 'executions':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="10" />
          <polyline points="12 6 12 12 16 14" />
        </svg>
      )
    case 'variables':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="10" />
          <line x1="2" y1="12" x2="22" y2="12" />
          <path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z" />
        </svg>
      )
    case 'data-tables':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect width="18" height="18" x="3" y="3" rx="2" />
          <line x1="3" y1="9" x2="21" y2="9" />
          <line x1="3" y1="15" x2="21" y2="15" />
          <line x1="9" y1="3" x2="9" y2="21" />
        </svg>
      )
    case 'knowledge':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M4 19.5A2.5 2.5 0 0 1 6.5 17H20" />
          <path d="M6.5 2H20v20H6.5A2.5 2.5 0 0 1 4 19.5v-15A2.5 2.5 0 0 1 6.5 2z" />
          <line x1="9" y1="7" x2="15" y2="7" />
          <line x1="9" y1="11" x2="13" y2="11" />
        </svg>
      )
    case 'approvals':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
          <polyline points="9 12 11 14 15 10" />
        </svg>
      )
    case 'templates':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <polygon points="12 2 2 7 12 12 22 7 12 2" />
          <polyline points="2 17 12 22 22 17" />
          <polyline points="2 12 12 17 22 12" />
        </svg>
      )
    case 'monitoring':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <line x1="18" y1="20" x2="18" y2="10" />
          <line x1="12" y1="20" x2="12" y2="4" />
          <line x1="6" y1="20" x2="6" y2="14" />
        </svg>
      )
    case 'integrations':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M12 2v6m0 8v6M2 12h6m8 0h6" />
          <rect x="8" y="8" width="8" height="8" rx="2" />
        </svg>
      )
    case 'tenants':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M3 21h18" />
          <path d="M5 21V7l7-4 7 4v14" />
          <path d="M9 9h1M14 9h1M9 13h1M14 13h1M9 17h1M14 17h1" />
        </svg>
      )
    case 'staff':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2" />
          <circle cx="9" cy="7" r="4" />
          <path d="M22 21v-2a4 4 0 0 0-3-3.87M16 3.13a4 4 0 0 1 0 7.75" />
        </svg>
      )
    case 'ai':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="m12 3-1.9 5.8a2 2 0 0 1-1.3 1.3L3 12l5.8 1.9a2 2 0 0 1 1.3 1.3L12 21l1.9-5.8a2 2 0 0 1 1.3-1.3L21 12l-5.8-1.9a2 2 0 0 1-1.3-1.3Z" />
        </svg>
      )
    case 'settings':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1 0 2.83 2 2 0 0 1-2.83 0l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-2 2 2 2 0 0 1-2-2v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83 0 2 2 0 0 1 0-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1-2-2 2 2 0 0 1 2-2h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 0-2.83 2 2 0 0 1 2.83 0l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 2-2 2 2 0 0 1 2 2v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 0 2 2 0 0 1 0 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 2 2 2 2 0 0 1-2 2h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      )
    case 'connector-tools':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18v3h3l6.3-6.3a4 4 0 0 0 5.4-5.4l-2.1 2.1-2.9-2.9z" />
        </svg>
      )
    case 'source-control':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="6" cy="6" r="3" />
          <circle cx="18" cy="18" r="3" />
          <path d="M6 9v3a3 3 0 0 0 3 3h6" />
          <path d="M18 15V9" />
        </svg>
      )
    case 'secret-vaults':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <rect x="3" y="3" width="18" height="18" rx="2" />
          <circle cx="12" cy="12" r="4" />
          <path d="M12 8v1M12 15v1M8 12h1M15 12h1" />
        </svg>
      )
    case 'trigger-center':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="3" />
          <path d="M12 2v3M12 19v3M4.2 4.2l2.1 2.1M17.7 17.7l2.1 2.1M2 12h3M19 12h3M4.2 19.8l2.1-2.1M17.7 6.3l2.1-2.1" />
        </svg>
      )
    case 'trigger-subscriptions':
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9" />
          <path d="M13.73 21a2 2 0 0 1-3.46 0" />
          <path d="M12 2v2" />
        </svg>
      )
    case 'help':
    default:
      return (
        <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
          <circle cx="12" cy="12" r="10" />
          <path d="M9.09 9a3 3 0 0 1 5.83 1c0 2-3 3-3 3" />
          <line x1="12" y1="17" x2="12.01" y2="17" />
        </svg>
      )
  }
}

const BUILDER_ROLES = ['admin', 'superadmin', 'member']
const ALL_ROLES = ['admin', 'superadmin', 'member', 'staff']

const NAV = [
  {
    section: 'Main',
    items: [
      { id: 'overview', label: 'Overview', path: '/overview', desc: 'Dashboard', roles: ALL_ROLES },
      { id: 'workflows', label: 'Workflows', path: '/workflows', desc: 'Your workflows', roles: ALL_ROLES },
      { id: 'integrations', label: 'Integrations', path: '/integrations', desc: 'Marketplace', roles: ALL_ROLES },
      { id: 'shared', label: 'Shared with you', path: '/shared', desc: 'Shared workflows', roles: BUILDER_ROLES },
    ],
  },
  {
    section: 'Workspace',
    items: [
      { id: 'credentials', label: 'Credentials', path: '/credentials', desc: 'Connections', roles: BUILDER_ROLES },
      { id: 'executions', label: 'Executions', path: '/executions', desc: 'Run history', roles: BUILDER_ROLES },
      { id: 'trigger-center', label: 'Trigger Center', path: '/trigger-center', desc: 'Armed triggers', roles: BUILDER_ROLES },
      { id: 'variables', label: 'Variables', path: '/variables', desc: 'Environment', roles: BUILDER_ROLES },
      { id: 'data-tables', label: 'Data Tables', path: '/data-tables', desc: 'Structured data', roles: BUILDER_ROLES },
      { id: 'knowledge', label: 'Knowledge', path: '/knowledge', desc: 'RAG collections', roles: BUILDER_ROLES },
    ],
  },
  {
    section: 'Automate & AI',
    items: [
      { id: 'ai', label: 'AI Studio', path: '/ai', desc: 'Generative workflows', roles: BUILDER_ROLES },
      { id: 'connector-tools', label: 'Connector Tools', path: '/connector-tools', desc: 'Agent-callable operations', roles: BUILDER_ROLES },
      { id: 'approvals', label: 'Approvals', path: '/approvals', desc: 'Awaiting decision', roles: BUILDER_ROLES },
      { id: 'templates', label: 'Templates', path: '/templates', desc: 'Gallery', roles: BUILDER_ROLES },
    ],
  },
  {
    section: 'Administration',
    items: [
      { id: 'staff', label: 'Staff', path: '/staff', desc: 'Tenant users', roles: ['admin'] },
      { id: 'tenants', label: 'Tenants', path: '/tenants', desc: 'All customers', roles: ['superadmin'] },
      { id: 'monitoring', label: 'Monitoring', path: '/monitoring', desc: 'System health', roles: BUILDER_ROLES },
      { id: 'settings', label: 'Settings', path: '/settings', desc: 'Tenant settings', roles: BUILDER_ROLES },
      { id: 'source-control', label: 'Source Control', path: '/source-control', desc: 'Git versioning', roles: BUILDER_ROLES },
      { id: 'secret-vaults', label: 'Secret Vaults', path: '/secret-vaults', desc: 'Workspace secrets', roles: BUILDER_ROLES },
      { id: 'trigger-subscriptions', label: 'Trigger Subscriptions', path: '/trigger-subscriptions', desc: 'Provider renewals', roles: BUILDER_ROLES },
      { id: 'help', label: 'Help', path: '/help', desc: 'Docs & support', roles: BUILDER_ROLES },
    ],
  },
]

function SidebarItem({ item, collapsed, mobileClose }) {
  const location = useLocation()
  const active = location.pathname === item.path || location.pathname.startsWith(item.path + '/')
  return (
    <NavLink
      to={item.path}
      onClick={mobileClose}
      className={`app-sidebar-item ${active ? 'active' : ''} ${collapsed ? 'collapsed' : ''}`}
      title={collapsed ? item.label : undefined}
      aria-label={item.label}
      aria-current={active ? 'page' : undefined}
    >
      <span className="app-sidebar-icon" aria-hidden="true">
        <NavIcon name={item.id} size={18} />
      </span>
      <span className="app-sidebar-label">
        <span className="app-sidebar-label-text">{item.label}</span>
        <span className="app-sidebar-label-desc">{item.desc}</span>
      </span>
      {active && !collapsed && (
        <span className="app-sidebar-active-indicator" aria-hidden="true" />
      )}
    </NavLink>
  )
}

export default function AppSidebar({ collapsed, onToggle, isMobile, mobileOpen, onMobileClose, onLogout }) {
  const sidebarClass = `app-sidebar ${collapsed ? 'is-collapsed' : 'is-expanded'} ${isMobile ? 'is-mobile' : ''} ${mobileOpen ? 'mobile-open' : ''}`
  const appName = useBrandingStore((s) => s.appName) || 'Flowsmith'
  const logoUrl = useBrandingStore((s) => s.logoUrl)
  const logoData = useBrandingStore((s) => s.logoData)
  const logoSrc = logoData || logoUrl
  const [user, setUser] = useState(() => getDynamicUser())

  useEffect(() => {
    const onUserUpdate = () => setUser(getDynamicUser())
    window.addEventListener('flowsmith_user_updated', onUserUpdate)
    return () => window.removeEventListener('flowsmith_user_updated', onUserUpdate)
  }, [])

  const role = user?.role || 'member'
  const visibleNav = NAV
    .map((group) => ({
      ...group,
      items: group.items.filter((item) => {
        // Staff management belongs to tenant admins; legacy personal-org
        // admins have no tenant and would only hit a 404 page.
        if (item.id === 'staff' && !user.tenant) return false
        return !item.roles || item.roles.includes(role)
      }),
    }))
    .filter((group) => group.items.length > 0)
  const tenantCode = user.tenant?.short_code

  const handleLogout = () => {
    try { localStorage.removeItem('flowsmith_user') } catch {}
    onLogout?.()
  }

  const content = (
    <>
      <div className="app-sidebar-brand">
        <div
          className={`app-sidebar-brand-mark ${logoSrc ? 'has-custom-logo' : ''}`}
          title={collapsed ? 'Click to open full tab' : appName}
          onClick={collapsed ? onToggle : undefined}
          style={{
            cursor: collapsed ? 'pointer' : undefined,
            padding: logoSrc ? 2 : 0,
          }}
          role={collapsed ? 'button' : 'img'}
          aria-label={collapsed ? 'Open full tab' : appName}
        >
          {logoSrc ? (
            <img
              src={logoSrc}
              alt={appName}
              style={{ width: '100%', height: '100%', objectFit: 'contain', borderRadius: 6 }}
            />
          ) : (
            <FlowsmithBrandMark size={20} variant="glyph" />
          )}
        </div>
        <span className="app-sidebar-brand-name">{appName}</span>
        {isMobile && (
          <button
            type="button"
            className="app-sidebar-mobile-close"
            onClick={onMobileClose}
            aria-label="Close sidebar"
            title="Close sidebar"
          >
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <line x1="18" y1="6" x2="6" y2="18" />
              <line x1="6" y1="6" x2="18" y2="18" />
            </svg>
          </button>
        )}
      </div>

      <nav className="app-sidebar-nav" aria-label="Main navigation">
        {visibleNav.map((group) => (
          <div key={group.section} className="app-sidebar-group">
            <div className="app-sidebar-group-label">{group.section}</div>
            <div className="app-sidebar-group-sep" aria-hidden="true" />
            <div className="app-sidebar-group-items">
              {group.items.map((item) => (
                <SidebarItem
                  key={item.path}
                  item={item}
                  collapsed={collapsed && !isMobile}
                  mobileClose={onMobileClose}
                />
              ))}
            </div>
          </div>
        ))}
      </nav>

      {/* Dynamic Authenticated User Footer */}
      <div className={`app-sidebar-user-footer ${collapsed && !isMobile ? 'is-collapsed' : ''}`}>
        <div className="sidebar-user-card" title={`${user.name} (${user.email})`}>
          <div className="sidebar-user-avatar">
            <span className="sidebar-avatar-initials">{user.initials}</span>
            <span className="sidebar-avatar-beacon" aria-hidden="true" />
          </div>
          {(!collapsed || isMobile) && (
            <div className="sidebar-user-info">
              <span className="sidebar-user-name">{user.name}</span>
              <span className="sidebar-user-email">{user.email}</span>
              {tenantCode && (
                <span className="sidebar-user-email" style={{ fontSize: 10.5, opacity: 0.75 }}>
                  tenant: {tenantCode}
                </span>
              )}
            </div>
          )}
          <button
            type="button"
            className="sidebar-user-logout"
            onClick={handleLogout}
            title="Log out"
            aria-label="Log out"
          >
            <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4" />
              <polyline points="16 17 21 12 16 7" />
              <line x1="21" y1="12" x2="9" y2="12" />
            </svg>
            <span>Log out</span>
          </button>
        </div>
      </div>
    </>
  )

  if (isMobile) {
    return (
      <>
        <aside className={sidebarClass} aria-label="Sidebar" aria-hidden={!mobileOpen}>
          {content}
        </aside>
        {mobileOpen && <div className="app-sidebar-backdrop" onClick={onMobileClose} aria-hidden="true" />}
      </>
    )
  }

  return (
    <aside className={sidebarClass} aria-label="Sidebar">
      {content}
    </aside>
  )
}
