import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import PageHeader from '../components/shared/PageHeader'
import { api } from '../api'
import './TenantsPage.css'

const EMPTY_FORM = { name: '', admin_email: '', admin_password: '' }

function TenantModal({ title, onClose, children }) {
  useEffect(() => {
    const onKey = (event) => {
      if (event.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  return createPortal(
    <div className="overlay" onClick={onClose}>
      <div
        className="confirm-dialog tenant-modal"
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="tenant-modal-head">
          <h3>{title}</h3>
          <button type="button" className="ghost small" onClick={onClose} aria-label="Close">
            ✕
          </button>
        </div>
        {children}
      </div>
    </div>,
    document.body,
  )
}

export default function TenantsPage() {
  const [tenants, setTenants] = useState([])
  const [form, setForm] = useState(EMPTY_FORM)
  const [busy, setBusy] = useState(false)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)

  const [editTarget, setEditTarget] = useState(null)
  const [editForm, setEditForm] = useState(null)
  const [editBusy, setEditBusy] = useState(false)
  const [editError, setEditError] = useState(null)

  const [deleteTarget, setDeleteTarget] = useState(null)
  const [deleteConfirm, setDeleteConfirm] = useState('')
  const [deleteBusy, setDeleteBusy] = useState(false)
  const [deleteError, setDeleteError] = useState(null)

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

  function openEdit(tenant) {
    setEditTarget(tenant)
    setEditForm({
      name: tenant.name || '',
      description: tenant.description || '',
      admin_email: tenant.admin_email || '',
      admin_password: '',
      require_mfa: Boolean(tenant.require_mfa),
    })
    setEditError(null)
  }

  function closeEdit() {
    setEditTarget(null)
    setEditForm(null)
    setEditError(null)
  }

  async function saveEdit(event) {
    event.preventDefault()
    if (!editTarget || !editForm) return
    setEditBusy(true)
    setEditError(null)
    try {
      const payload = {
        name: editForm.name.trim(),
        description: editForm.description,
        require_mfa: Boolean(editForm.require_mfa),
      }
      if (editForm.admin_email.trim() && editForm.admin_email.trim() !== editTarget.admin_email) {
        payload.admin_email = editForm.admin_email.trim()
      }
      if (editForm.admin_password) payload.admin_password = editForm.admin_password
      await api.updateTenant(editTarget.id, payload)
      setNotice(`Tenant “${editForm.name.trim()}” updated.`)
      closeEdit()
      await refresh()
    } catch (err) {
      setEditError(err.message || 'Could not update tenant.')
    } finally {
      setEditBusy(false)
    }
  }

  function openDelete(tenant) {
    setDeleteTarget(tenant)
    setDeleteConfirm('')
    setDeleteError(null)
  }

  function closeDelete() {
    setDeleteTarget(null)
    setDeleteConfirm('')
    setDeleteError(null)
  }

  async function confirmDelete() {
    if (!deleteTarget) return
    setDeleteBusy(true)
    setDeleteError(null)
    try {
      await api.purgeTenant(deleteTarget.id, deleteConfirm.trim())
      setNotice(`Tenant “${deleteTarget.name}” and all of its data were permanently deleted.`)
      closeDelete()
      await refresh()
    } catch (err) {
      setDeleteError(err.message || 'Could not delete tenant.')
    } finally {
      setDeleteBusy(false)
    }
  }

  function copyUrl(code) {
    const url = `${window.location.origin}/t/${code}`
    navigator.clipboard?.writeText(url).then(
      () => setNotice(`Copied ${url}`),
      () => setNotice(url),
    )
  }

  const deleteExpected = deleteTarget?.short_code || deleteTarget?.name || ''
  const deleteCanConfirm =
    Boolean(deleteExpected) &&
    deleteConfirm.trim().toLowerCase() === String(deleteExpected).toLowerCase()

  return (
    <div className="page tenants-page">
      <PageHeader
        title="Tenants"
        description="Create isolated tenants, their first admin account, and a default workspace. Each tenant gets a unique short code used in login URLs."
      />

      {error && <div className="banner-inline err">{error}</div>}
      {notice && <div className="banner-inline ok">{notice}</div>}

      <form onSubmit={createTenant} className="surface-card tenant-create-card">
        <div className="surface-card-head">
          <div>
            <h2>Create a tenant</h2>
            <p>Provision an isolated organization, its first admin, and a default workspace.</p>
          </div>
        </div>
        <div className="tenant-create-grid">
          <label className="ui-field">
            <span className="ui-field-label">Tenant / company name</span>
            <input
              required
              placeholder="Acme Corporation"
              value={form.name}
              onChange={(e) => setForm((f) => ({ ...f, name: e.target.value }))}
            />
          </label>
          <label className="ui-field">
            <span className="ui-field-label">Admin email</span>
            <input
              required
              type="email"
              placeholder="admin@acme.com"
              value={form.admin_email}
              onChange={(e) => setForm((f) => ({ ...f, admin_email: e.target.value }))}
            />
          </label>
          <label className="ui-field">
            <span className="ui-field-label">Temporary admin password</span>
            <input
              required
              type="password"
              minLength={8}
              placeholder="At least 8 characters"
              value={form.admin_password}
              onChange={(e) => setForm((f) => ({ ...f, admin_password: e.target.value }))}
            />
          </label>
          <button type="submit" className="primary" disabled={busy}>
            {busy ? 'Creating…' : 'Create tenant'}
          </button>
        </div>
      </form>

      {loading ? (
        <p className="hint">Loading tenants…</p>
      ) : tenants.length === 0 ? (
        <p className="hint">No tenants yet. Create the first tenant above.</p>
      ) : (
        <div className="table-wrap">
          <table className="data-table tenants-table">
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
                    <div className="hint tenant-url-hint">
                      {window.location.origin}/t/{tenant.short_code}
                    </div>
                  </td>
                  <td className="tenant-admin-cell">{tenant.admin_email || '-'}</td>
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
                    <div className="tenant-actions">
                      <button type="button" className="ghost small" onClick={() => openEdit(tenant)}>
                        Edit
                      </button>
                      <button type="button" className="ghost small" onClick={() => toggleActive(tenant)}>
                        {tenant.is_active ? 'Suspend' : 'Reactivate'}
                      </button>
                      <button type="button" className="danger small" onClick={() => openDelete(tenant)}>
                        Delete
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {editTarget && editForm && (
        <TenantModal title={`Edit “${editTarget.name}”`} onClose={closeEdit}>
          <form onSubmit={saveEdit} className="tenant-modal-form">
            {editError && <div className="banner-inline err">{editError}</div>}
            <label>
              Tenant name
              <input
                required
                value={editForm.name}
                onChange={(e) => setEditForm((current) => ({ ...current, name: e.target.value }))}
                autoFocus
              />
            </label>
            <label>
              Description
              <textarea
                rows={2}
                value={editForm.description}
                onChange={(e) => setEditForm((current) => ({ ...current, description: e.target.value }))}
              />
            </label>
            <div className="tenant-modal-section">
              <strong>Admin details</strong>
              <span className="hint">Changes apply to the tenant’s first/primary admin account.</span>
            </div>
            <label>
              Admin email
              <input
                type="email"
                required
                value={editForm.admin_email}
                onChange={(e) => setEditForm((current) => ({ ...current, admin_email: e.target.value }))}
              />
            </label>
            <label>
              New admin password
              <input
                type="password"
                minLength={8}
                placeholder="Leave blank to keep the current password"
                value={editForm.admin_password}
                onChange={(e) => setEditForm((current) => ({ ...current, admin_password: e.target.value }))}
              />
            </label>
            <label className="tenant-checkbox">
              <input
                type="checkbox"
                checked={editForm.require_mfa}
                onChange={(e) => setEditForm((current) => ({ ...current, require_mfa: e.target.checked }))}
              />
              Require MFA for tenant users
            </label>
            <div className="tenant-modal-note">
              Login URL: <code>{window.location.origin}/t/{editTarget.short_code}</code>
            </div>
            <div className="confirm-actions">
              <button type="button" className="ghost" onClick={closeEdit} disabled={editBusy}>
                Cancel
              </button>
              <button type="submit" className="primary" disabled={editBusy}>
                {editBusy ? 'Saving…' : 'Save changes'}
              </button>
            </div>
          </form>
        </TenantModal>
      )}

      {deleteTarget && (
        <TenantModal title={`Delete “${deleteTarget.name}” permanently?`} onClose={closeDelete}>
          <div className="tenant-delete-warning">
            <p>
              This permanently deletes <strong>{deleteTarget.name}</strong> and <strong>all of its data</strong>.
              That includes its admin and staff accounts, workspaces, workflows and versions, executions and
              logs, credentials, variables, data tables, files, knowledge collections, approvals, connector
              packs, and templates.
            </p>
            <p className="tenant-delete-strong">This cannot be undone.</p>
          </div>
          {deleteError && <div className="banner-inline err">{deleteError}</div>}
          <label className="tenant-confirm-label">
            <span>Type <code>{deleteExpected}</code> to confirm</span>
            <input
              value={deleteConfirm}
              onChange={(e) => setDeleteConfirm(e.target.value)}
              placeholder={deleteExpected}
              autoFocus
              autoComplete="off"
              spellCheck={false}
            />
          </label>
          <div className="confirm-actions">
            <button type="button" className="ghost" onClick={closeDelete} disabled={deleteBusy}>
              Cancel
            </button>
            <button
              type="button"
              className="danger"
              onClick={confirmDelete}
              disabled={deleteBusy || !deleteCanConfirm}
            >
              {deleteBusy ? 'Deleting…' : 'Delete tenant permanently'}
            </button>
          </div>
        </TenantModal>
      )}
    </div>
  )
}
