import { useEffect, useState } from 'react'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'

const EMPTY_FORM = { name: '', admin_email: '', admin_password: '' }

export default function TenantsPage() {
  const [tenants, setTenants] = useState([])
  const [form, setForm] = useState(EMPTY_FORM)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  async function refresh() {
    setLoading(true)
    try {
      const data = await api.listTenants()
      setTenants(Array.isArray(data) ? data : [])
      setError(null)
    } catch (err) {
      setError(err.message || 'Could not load tenants.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => { refresh() }, []) // eslint-disable-line react-hooks/exhaustive-deps

  async function createTenant(event) {
    event.preventDefault()
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const created = await api.createTenant(form)
      setNotice(
        `Tenant “${created.name}” created. Admin: ${created.admin_email}. ` +
        `Share the password you entered; it is not shown again.`,
      )
      setForm(EMPTY_FORM)
      await refresh()
    } catch (err) {
      setError(err.message || 'Could not create tenant.')
    } finally {
      setBusy(false)
    }
  }

  async function toggleActive(tenant) {
    setError(null)
    try {
      await api.updateTenant(tenant.id, { is_active: !tenant.is_active })
      await refresh()
    } catch (err) {
      setError(err.message || 'Could not update tenant.')
    }
  }

  function copyUrl(code) {
    const url = `${window.location.origin}/t/${code}`
    navigator.clipboard?.writeText(url).then(
      () => setNotice(`Copied ${url}`),
      () => setNotice(url),
    )
  }

  return (
    <div className="page">
      <PageHeader
        title="Tenants"
        description="Create isolated tenants, their first admin account, and a default workspace. Each tenant gets a unique short code used in login URLs."
      />

      {error && <div className="banner-inline err">{error}</div>}
      {notice && <div className="banner-inline ok">{notice}</div>}

      <form onSubmit={createTenant} className="inline-form" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 24 }}>
        <input
          required
          placeholder="Tenant / company name"
          value={form.name}
          onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
          style={{ minWidth: 220 }}
        />
        <input
          required
          type="email"
          placeholder="Tenant admin email"
          value={form.admin_email}
          onChange={(e) => setForm((f) => ({ ...f, admin_email: e.target.value }))}
          style={{ minWidth: 240 }}
        />
        <input
          required
          type="password"
          minLength={8}
          placeholder="Tenant admin password"
          value={form.admin_password}
          onChange={(e) => setForm((f) => ({ ...f, admin_password: e.target.value }))}
          style={{ minWidth: 200 }}
        />
        <button type="submit" className="primary" disabled={busy}>
          {busy ? 'Creating…' : 'Create tenant'}
        </button>
      </form>

      {loading ? (
        <p className="hint">Loading tenants…</p>
      ) : tenants.length === 0 ? (
        <p className="hint">No tenants yet. Create the first tenant above.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Tenant</th>
                <th>Short code / login URL</th>
                <th>Admin</th>
                <th>Users</th>
                <th>Status</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {tenants.map((tenant) => (
                <tr key={tenant.id}>
                  <td>
                    <strong style={{ color: '#f8fafc' }}>{tenant.name}</strong>
                    <div className="hint" style={{ fontSize: 11 }}>{tenant.id}</div>
                  </td>
                  <td>
                    <code className="exec-id-cell">{tenant.short_code}</code>
                    <div style={{ marginTop: 4 }}>
                      <button type="button" className="ghost small" onClick={() => copyUrl(tenant.short_code)}>
                        Copy tenant URL
                      </button>
                    </div>
                    <div className="hint" style={{ fontSize: 11 }}>
                      {window.location.origin}/t/{tenant.short_code}
                    </div>
                  </td>
                  <td>{tenant.admin_email || '—'}</td>
                  <td>{tenant.user_count}</td>
                  <td>
                    <span
                      className="badge"
                      style={{
                        background: tenant.is_active ? 'rgba(16, 185, 129, 0.15)' : 'rgba(239, 68, 68, 0.15)',
                        color: tenant.is_active ? '#34d399' : '#f87171',
                      }}
                    >
                      {tenant.is_active ? 'Active' : 'Suspended'}
                    </span>
                  </td>
                  <td>
                    <button type="button" className="ghost small" onClick={() => toggleActive(tenant)}>
                      {tenant.is_active ? 'Suspend' : 'Reactivate'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
