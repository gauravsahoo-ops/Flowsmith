import { useCallback, useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import PageHeader from '../components/shared/PageHeader'
import EmptyState from '../components/shared/EmptyState'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import { api } from '../api'
import './TriggerCenterPage.css'

const TABS = [
  { id: 'all', label: 'All triggers' },
  { id: 'webhooks', label: 'Webhooks' },
  { id: 'schedules', label: 'Schedules' },
  { id: 'polling', label: 'Polling' },
  { id: 'subscriptions', label: 'Provider subscriptions' },
]

function fmtTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

function healthClass(value) {
  if (value === 'healthy' || value === 'active') return 'healthy'
  if (value === 'paused') return 'paused'
  return 'error'
}

function TypeIcon({ type }) {
  if (type === 'webhooks') {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M18 8A6 6 0 0 0 6 8c0 7-3 9-3 9h18s-3-2-3-9" />
        <path d="M13.73 21a2 2 0 0 1-3.46 0" />
      </svg>
    )
  }
  if (type === 'schedules') {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <circle cx="12" cy="12" r="9" />
        <polyline points="12 7 12 12 15 14" />
      </svg>
    )
  }
  if (type === 'polling') {
    return (
      <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
        <path d="M21 12a9 9 0 1 1-3-6.7" />
        <polyline points="21 3 21 9 15 9" />
      </svg>
    )
  }
  return (
    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />
      <polyline points="9 12 11 14 15 10" />
    </svg>
  )
}

export default function TriggerCenterPage() {
  const navigate = useNavigate()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)
  const [notice, setNotice] = useState(null)
  const [tab, setTab] = useState('all')
  const [busyId, setBusyId] = useState('')

  const load = useCallback(async () => {
    setLoading(true)
    setError(null)
    try {
      setData(await api.getTriggerOverview())
    } catch (err) {
      setError(err?.message || 'Failed to load trigger health.')
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => { load() }, [load])

  const counts = data?.counts || { webhooks: 0, schedules: 0, polling: 0, subscriptions: 0, deliveries: 0, unhealthy: 0 }
  const total = counts.webhooks + counts.schedules + counts.polling + counts.subscriptions

  const tabCounts = {
    all: total,
    webhooks: counts.webhooks,
    schedules: counts.schedules,
    polling: counts.polling,
    subscriptions: counts.subscriptions,
  }

  async function pollingAction(row, action, payload) {
    const key = `poll-${row.id}`
    setBusyId(key)
    setError(null)
    setNotice(null)
    try {
      if (action === 'run') {
        await api.runPollingTrigger(row.id)
        setNotice(`Poll requested for ${row.workflow_name}.`)
      } else if (action === 'reset') {
        if (!window.confirm(`Reset the deduplication cursor for ${row.workflow_name}? Previously seen items may fire again.`)) return
        await api.resetPollingTrigger(row.id)
        setNotice(`Cursor reset for ${row.workflow_name}.`)
      } else {
        await api.updatePollingTrigger(row.id, payload)
        setNotice(payload.status === 'paused' ? 'Polling paused.' : 'Polling resumed.')
      }
      await load()
    } catch (err) {
      setError(err?.message || 'Trigger action failed.')
    } finally {
      setBusyId('')
    }
  }

  async function copyWebhook(row) {
    const url = `${window.location.origin}/api/webhooks/${row.path}`
    try {
      await navigator.clipboard.writeText(url)
      setNotice('Webhook URL copied.')
    } catch {
      setNotice(url)
    }
  }

  function openWorkflow(row) {
    navigate(`/workflows/${row.workflow_id}`)
  }

  const renderRows = () => {
    if (loading) return <LoadingSkeleton rows={5} />
    if (error) return <div className="banner-inline err">{error}</div>
    if (tab === 'all' && total === 0) {
      return (
        <EmptyState
          icon="workflows"
          title="No triggers are armed"
          description="Activate a workflow with a webhook, schedule, polling, or provider subscription trigger and it will appear here."
          action={<button className="primary" onClick={() => navigate('/workflows')}>Go to workflows</button>}
        />
      )
    }

    const rows = []
    const visible = tab === 'all' ? ['webhooks', 'schedules', 'polling', 'subscriptions'] : [tab]
    for (const type of visible) {
      for (const item of data?.[type] || []) rows.push({ type, item })
    }
    if (rows.length === 0) {
      return <p className="ui-empty-row">No {tab.replace('_', ' ')} registered.</p>
    }

    return (
      <div className="trigger-list">
        {rows.map(({ type, item }) => {
          const isPolling = type === 'polling'
          const statusValue = item.health || item.status
          const busy = isPolling && busyId === `poll-${item.id}`
          return (
            <article key={`${type}-${item.id}`} className={`trigger-card trigger-card--${type}`}>
              <div className={`trigger-card-icon trigger-card-icon--${type}`} aria-hidden="true">
                <TypeIcon type={type} />
              </div>
              <div className="trigger-card-body">
                <div className="trigger-card-title-row">
                  <strong className="trigger-card-title">{item.workflow_name}</strong>
                  <span className={`trigger-health ${healthClass(statusValue)}`}>{statusValue}</span>
                </div>
                <div className="trigger-card-meta">
                  {type === 'webhooks' && <><span className="trigger-code">{item.method}</span><span>{item.path}</span></>}
                  {type === 'schedules' && <><span className="trigger-code">{item.cron}</span><span>{item.timezone}</span></>}
                  {type === 'polling' && <><span className="trigger-code">{item.method}</span><span className="trigger-url">{item.url}</span></>}
                  {type === 'subscriptions' && <><span className="trigger-code">{item.provider}</span><span>{item.resource}</span></>}
                </div>
                <div className="trigger-card-submeta">
                  {type === 'webhooks' && <span>last delivery {fmtTime(item.last_delivery_at)}{item.last_delivery_status ? ` · ${item.last_delivery_status}` : ''}</span>}
                  {type === 'schedules' && <span>next run {fmtTime(item.next_run_at)} · last fired {fmtTime(item.last_fired_at)}</span>}
                  {type === 'polling' && <span>every {item.interval_seconds}s · next {fmtTime(item.next_poll_at)} · seen {item.seen_count}{item.has_cursor ? ' · cursor saved' : ''}</span>}
                  {type === 'subscriptions' && <span>expires {fmtTime(item.expires_at)} · renewed {fmtTime(item.last_renewed_at)}</span>}
                  {type === 'polling' && item.last_error && <span className="trigger-error">{item.last_error}</span>}
                </div>
              </div>
              <div className="trigger-card-actions">
                {type === 'webhooks' && (
                  <button type="button" className="ghost small" onClick={() => copyWebhook(item)}>Copy URL</button>
                )}
                {type === 'subscriptions' && (
                  <button type="button" className="ghost small" onClick={() => navigate('/trigger-subscriptions')}>Manage</button>
                )}
                {isPolling && (
                  <>
                    <button type="button" className="ghost small" onClick={() => pollingAction(item, 'run')} disabled={Boolean(busyId)}>
                      {busy ? 'Requesting…' : 'Run now'}
                    </button>
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => pollingAction(item, item.status === 'active' ? 'pause' : 'resume', { status: item.status === 'active' ? 'paused' : 'active' })}
                      disabled={Boolean(busyId)}
                    >
                      {item.status === 'active' ? 'Pause' : 'Resume'}
                    </button>
                    <button type="button" className="ghost small" onClick={() => pollingAction(item, 'reset')} disabled={Boolean(busyId)}>
                      Reset cursor
                    </button>
                  </>
                )}
                <button type="button" className="ghost small" onClick={() => openWorkflow(item)}>Open workflow</button>
              </div>
            </article>
          )
        })}
      </div>
    )
  }

  return (
    <div className="page trigger-center-page">
      <PageHeader
        title="Trigger Center"
        description="See every armed webhook, schedule, polling trigger and provider subscription in one place."
        actions={
          <button className="ghost" type="button" onClick={load} disabled={loading}>
            {loading ? 'Refreshing…' : 'Refresh'}
          </button>
        }
      />

      {notice && <div className="banner-inline ok">{notice}</div>}
      {error && <div className="banner-inline err">{error}</div>}

      <div className="trigger-stat-grid">
        <div className="trigger-stat">
          <span className="trigger-stat-icon"><TypeIcon type="webhooks" /></span>
          <div><strong>{counts.webhooks}</strong><span>Webhooks</span></div>
        </div>
        <div className="trigger-stat">
          <span className="trigger-stat-icon"><TypeIcon type="schedules" /></span>
          <div><strong>{counts.schedules}</strong><span>Schedules</span></div>
        </div>
        <div className="trigger-stat">
          <span className="trigger-stat-icon"><TypeIcon type="polling" /></span>
          <div><strong>{counts.polling}</strong><span>Polling triggers</span></div>
        </div>
        <div className="trigger-stat">
          <span className="trigger-stat-icon"><TypeIcon type="subscriptions" /></span>
          <div><strong>{counts.subscriptions}</strong><span>Provider subscriptions</span></div>
        </div>
        <div className={`trigger-stat ${counts.unhealthy ? 'trigger-stat--warn' : ''}`}>
          <span className="trigger-stat-icon"><TypeIcon type="schedules" /></span>
          <div><strong>{counts.unhealthy}</strong><span>Need attention</span></div>
        </div>
      </div>

      <div className="trigger-tabbar" role="tablist" aria-label="Trigger types">
        {TABS.map((item) => (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={tab === item.id}
            className={`trigger-tab ${tab === item.id ? 'active' : ''}`}
            onClick={() => setTab(item.id)}
          >
            {item.label}
            <span>{tabCounts[item.id] ?? 0}</span>
          </button>
        ))}
      </div>

      {renderRows()}

      <section className="trigger-deliveries">
        <div className="surface-card-head" style={{ marginBottom: 12 }}>
          <div>
            <h2>Recent webhook deliveries</h2>
            <p>Last {counts.deliveries} inbound events across your accessible workflows.</p>
          </div>
        </div>
        {data?.deliveries?.length ? (
          <div className="table-wrap">
            <table className="data-table trigger-delivery-table">
              <thead>
                <tr><th>Workflow</th><th>Path</th><th>Status</th><th>Code</th><th>Received</th><th>Execution</th></tr>
              </thead>
              <tbody>
                {data.deliveries.map((delivery) => (
                  <tr key={delivery.id}>
                    <td>{delivery.workflow_name}</td>
                    <td><code className="trigger-code">{delivery.path}</code></td>
                    <td><span className={`trigger-health ${healthClass(delivery.status)}`}>{delivery.status}</span></td>
                    <td>{delivery.response_code || '—'}</td>
                    <td>{fmtTime(delivery.received_at)}</td>
                    <td>
                      {delivery.execution_id ? (
                        <button type="button" className="linklike" onClick={() => navigate(`/executions/${delivery.execution_id}`)}>
                          Open run
                        </button>
                      ) : '—'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="ui-empty-row">No webhook deliveries recorded yet.</p>
        )}
      </section>
    </div>
  )
}
