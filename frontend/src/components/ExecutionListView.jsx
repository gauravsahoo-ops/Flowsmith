import { NodeIcon } from './NodeIcons'
import './ExecutionListView.css'

const STATUS_LABEL = {
  running: 'Running',
  queued: 'Queued',
  success: 'Success',
  failed: 'Failed',
  cancelled: 'Cancelled',
  waiting_approval: 'Waiting Approval',
  partial_success: 'Partial Success',
  retrying: 'Retrying',
}

function fmtDateTime(iso) {
  if (!iso) return '—'
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString(undefined, {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
    second: '2-digit',
  })
}

function fmtRuntime(start, end, durationMs) {
  if (durationMs != null) {
    const value = Number(durationMs)
    if (value < 1000) return `${Math.round(value)}ms`
    if (value < 60_000) return `${(value / 1000).toFixed(2)}s`
    return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
  }
  if (!start) return '—'
  const ms = end ? new Date(end) - new Date(start) : Date.now() - new Date(start)
  if (!Number.isFinite(ms) || ms < 0) return '—'
  return fmtRuntime(null, null, ms)
}

function isTerminal(status) {
  return ['success', 'failed', 'cancelled', 'partial_success'].includes(status)
}

export default function ExecutionListView({ rows, onOpen, onRerun }) {
  return (
    <div className="exec-txn-list-wrap">
      <table className="exec-txn-list">
        <thead>
          <tr>
            <th>Transaction</th>
            <th>Status</th>
            <th>Start Time</th>
            <th>Last Active</th>
            <th>Runtime</th>
            <th className="exec-txn-actions-head">Actions</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const lastActive = row.finished_at || row.updated_at || row.started_at
            const runtime = fmtRuntime(row.started_at, row.finished_at, row.duration_ms)
            return (
              <tr
                key={row.id}
                className="exec-txn-row"
                tabIndex={0}
                onClick={() => onOpen?.(row)}
                onKeyDown={(event) => {
                  if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault()
                    onOpen?.(row)
                  }
                }}
              >
                <td>
                  <div className="exec-txn-name">
                    <span className="exec-txn-icon">
                      <NodeIcon type={row.source_connector || row.destination_connector} size={20} />
                    </span>
                    <div>
                      <strong>{row.workflow_name || row.workflow_id || 'Workflow'}</strong>
                      <code title={row.id}>{row.id.length > 20 ? `${row.id.slice(0, 18)}…` : row.id}</code>
                    </div>
                  </div>
                </td>
                <td>
                  <span className={`exec-txn-status status-${row.status || 'unknown'}`}>
                    <span className="exec-txn-dot" />
                    {STATUS_LABEL[row.status] || row.status || 'Unknown'}
                  </span>
                </td>
                <td className="exec-txn-time" title={row.started_at ? new Date(row.started_at).toLocaleString() : ''}>
                  {fmtDateTime(row.started_at)}
                </td>
                <td className="exec-txn-time" title={lastActive ? new Date(lastActive).toLocaleString() : ''}>
                  {row.status === 'running' || row.status === 'queued' ? 'In progress' : fmtDateTime(lastActive)}
                </td>
                <td className="exec-txn-runtime">{runtime}</td>
                <td>
                  <div className="exec-txn-actions">
                    <button
                      type="button"
                      title="View transaction details"
                      aria-label={`View transaction ${row.id}`}
                      onClick={(event) => {
                        event.stopPropagation()
                        onOpen?.(row)
                      }}
                    >
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                        <circle cx="12" cy="12" r="9" />
                        <line x1="12" y1="11" x2="12" y2="16" />
                        <line x1="12" y1="8" x2="12.01" y2="8" />
                      </svg>
                    </button>
                    {onRerun && isTerminal(row.status) && (
                      <button
                        type="button"
                        title="Re-run transaction"
                        aria-label={`Re-run transaction ${row.id}`}
                        onClick={(event) => {
                          event.stopPropagation()
                          onRerun(row)
                        }}
                      >
                        <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                          <path d="M21 12a9 9 0 1 1-3.2-6.9" />
                          <polyline points="21 3 21 9 15 9" />
                        </svg>
                      </button>
                    )}
                  </div>
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}
