import { useEffect, useState } from 'react'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'

export default function StaffPage() {
  const [me, setMe] = useState(null)
  const [users, setUsers] = useState([])
  const [form, setForm] = useState({ email: '', password: '' })
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  const tenantId = me?.tenant?.id
  const tenantCode = me?.tenant?.short_code

  async function refresh() {
    try {
      const [profile, list] = await Promise.all([api.getMe(), api.listTenantUsers(tenantId)])
      setMe(profile)
      setUsers(Array.isArray(list) ? list : [])
      setError(null)
    } catch (err) {
      setError(err.message || 'Could not load staff accounts.')
    } finally {
      setLoading(false)
    }
  }

  useEffect(() => {
    api.getMe()
      .then((profile) => {
        setMe(profile)
        if (profile?.tenant?.id) {
          return api.listTenantUsers(profile.tenant.id)
        }
        return []
      })
      .then((list) => setUsers(Array.isArray(list) ? list : []))
      .catch((err) => setError(err.message || 'Could not load staff accounts.'))
      .finally(() => setLoading(false))
  }, [])

  async function createStaff(event) {
    event.preventDefault()
    if (!tenantId) return
    setBusy(true)
    setError(null)
    setNotice(null)
    try {
      const created = await api.createTenantUser(tenantId, { ...form, role: 'staff' })
      setNotice(`Staff account ${created.email} created.`)
      setForm({ email: '', password: '' })
      await refresh()
    } catch (err) {
      setError(err.message || 'Could not create staff account.')
    } finally {
      setBusy(false)
    }
  }

  async function toggleActive(target) {
    setError(null)
    try {
      await api.updateTenantUser(tenantId, target.id, { active: !target.active })
      await refresh()
    } catch (err) {
      setError(err.message || 'Could not update the account.')
    }
  }

  async function deactivate(target) {
    if (!window.confirm(`Deactivate ${target.email}? Their sessions will be revoked.`)) return
    setError(null)
    try {
      await api.deactivateTenantUser(tenantId, target.id)
      setNotice(`${target.email} deactivated.`)
      await refresh()
    } catch (err) {
      setError(err.message || 'Could not deactivate the account.')
    }
  }

  async function resetPassword(target) {
    const password = window.prompt(`New password for ${target.email}:`)
    if (!password) return
    setError(null)
    setNotice(null)
    try {
      await api.updateTenantUser(tenantId, target.id, { password })
      setNotice(`Password reset for ${target.email}.`)
    } catch (err) {
      setError(err.message || 'Could not reset the password.')
    }
  }

  return (
    <div className="page">
      <PageHeader
        title="Staff"
        description={`Manage staff accounts inside ${me?.tenant?.name || 'your tenant'}. Staff have Overview, Workflows, and Integrations access only.`}
      />

      {error && <div className="banner-inline err">{error}</div>}
      {notice && <div className="banner-inline ok">{notice}</div>}

      {tenantCode && (
        <p className="hint" style={{ marginBottom: 18 }}>
          Tenant login URL: <code>{window.location.origin}/t/{tenantCode}</code>
        </p>
      )}

      <form onSubmit={createStaff} className="inline-form" style={{ flexWrap: 'wrap', gap: 10, marginBottom: 24 }}>
        <input
          required
          type="email"
          placeholder="Staff email"
          value={form.email}
          onChange={(e) => setForm((f) => ({ ...f, email: e.target.value }))}
          style={{ minWidth: 240 }}
        />
        <input
          required
          type="password"
          minLength={8}
          placeholder="Temporary password"
          value={form.password}
          onChange={(e) => setForm((f) => ({ ...f, password: e.target.value }))}
          style={{ minWidth: 200 }}
        />
        <button type="submit" className="primary" disabled={busy || !tenantId}>
          {busy ? 'Creating…' : 'Add staff'}
        </button>
      </form>

      {loading ? (
        <p className="hint">Loading accounts…</p>
      ) : users.length === 0 ? (
        <p className="hint">No accounts yet. Add your first staff member above.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Email</th>
                <th>Role</th>
                <th>Status</th>
                <th>Created</th>
                <th>Actions</th>
              </tr>
            </thead>
            <tbody>
              {users.map((user) => (
                <tr key={user.id}>
                  <td>
                    <strong style={{ color: '#f8fafc' }}>{user.email}</strong>
                    {me?.id === user.id && <span className="hint"> (you)</span>}
                  </td>
                  <td>
                    <span className="badge">{user.role}</span>
                  </td>
                  <td>
                    <span
                      className="badge"
                      style={{
                        background: user.active ? 'rgba(16, 185, 129, 0.15)' : 'rgba(239, 68, 68, 0.15)',
                        color: user.active ? '#34d399' : '#f87171',
                      }}
                    >
                      {user.active ? 'Active' : 'Inactive'}
                    </span>
                  </td>
                  <td>{user.created_at ? String(user.created_at).slice(0, 10) : '—'}</td>
                  <td>
                    {me?.id !== user.id && user.role === 'staff' && (
                      <div style={{ display: 'flex', gap: 8 }}>
                        <button type="button" className="ghost small" onClick={() => toggleActive(user)}>
                          {user.active ? 'Disable' : 'Enable'}
                        </button>
                        <button type="button" className="ghost small" onClick={() => resetPassword(user)}>
                          Reset password
                        </button>
                        {user.active && (
                          <button
                            type="button"
                            className="ghost small"
                            style={{ color: '#f87171' }}
                            onClick={() => deactivate(user)}
                          >
                            Remove
                          </button>
                        )}
                      </div>
                    )}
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
