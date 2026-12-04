import { useEffect, useMemo, useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { api } from '../api'
import PageHeader from '../components/shared/PageHeader'
import LoadingSkeleton from '../components/shared/LoadingSkeleton'
import ExecutionTransaction from '../components/ExecutionTransaction'
import { NodeIcon } from '../components/NodeIcons'
import './ExecutionTransactionDetailPage.css'

function fmtTime(value) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return '—'
  return date.toLocaleString()
}

function fmtDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return '—'
  const value = Number(ms)
  if (value < 1000) return `${Math.round(value)}ms`
  if (value < 60_000) return `${(value / 1000).toFixed(2)}s`
  return `${Math.floor(value / 60_000)}m ${Math.round((value % 60_000) / 1000)}s`
}

function shortUrl(value) {
  if (!value) return '—'
  try {
    const url = new URL(value)
    return `${url.host}${url.pathname}${url.search}`
  } catch {
    return String(value)
  }
}

export default function ExecutionTransactionDetailPage() {
  const { id, txnId } = useParams()
  const navigate = useNavigate()
  const [data, setData] = useState(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    setError(null)
    api
      .getExecutionRequestDetail(id, txnId)
      .then((res) => {
        if (active) setData(res)
      })
      .catch((err) => {
        if (active) setError(err.message || 'Could not load this transaction.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [id, txnId])

  const status = useMemo(() => {
    if (!data) return null
    if (data.step_status === 'failed' || data.step_status === 'error') return 'failed'
    if (data.error_message) return 'failed'
    if (data.http_status_code != null && data.http_status_code >= 400) return 'failed'
    return 'success'
  }, [data])

  const backTo = data?.node_id
    ? `/executions/${id}/transactions?node=${encodeURIComponent(data.node_id)}`
    : `/executions/${id}/transactions`

  if (loading) {
    return (
      <div className="page">
        <LoadingSkeleton rows={7} />
      </div>
    )
  }

  if (error || !data) {
    return (
      <div className="page">
        <PageHeader
          title="Transaction"
          breadcrumbs={[
            { label: 'Executions', href: '/executions' },
            { label: id, href: `/executions/${id}` },
            { label: 'Transactions', href: backTo },
          ]}
          actions={<button className="ghost" onClick={() => navigate(backTo)}>← Back to Transactions</button>}
        />
        <div className="banner-inline err">{error || 'Transaction not found.'}</div>
      </div>
    )
  }

  return (
    <div className="page exec-txn-detail-page">
      <PageHeader
        title="Transaction Details"
        description={`${data.node_name || data.node_id} · ${data.http_method || 'HTTP'} ${shortUrl(data.endpoint_url)}`}
        breadcrumbs={[
          { label: 'Executions', href: '/executions' },
          { label: id, href: `/executions/${id}` },
          { label: 'Transactions', href: backTo },
          { label: data.id },
        ]}
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <button className="ghost" onClick={() => navigate(backTo)}>
              ← Back to Transactions
            </button>
            <button className="ghost" onClick={() => navigate(`/executions/${id}`)}>
              Execution Overview
            </button>
          </div>
        }
      />

      <div className="exec-txn-detail-meta">
        <div className="exec-txn-detail-node">
          <span className="exec-txn-detail-icon"><NodeIcon type={data.node_type || data.node_id} size={22} /></span>
          <div>
            <strong>{data.node_name || data.node_id}</strong>
            <span>{data.node_id}</span>
          </div>
        </div>
        <div className="exec-txn-detail-facts">
          <span className={`exec-txn-detail-status status-${status}`}>
            {status === 'failed' ? 'Failed' : 'Success'}
          </span>
          {data.http_status_code != null && (
            <span className={`exec-txn-detail-http status-${data.http_status_code < 400 ? 'success' : 'failed'}`}>
              HTTP {data.http_status_code}
            </span>
          )}
          <span>{fmtDuration(data.duration_ms)}</span>
          <span>{fmtTime(data.created_at)}</span>
          <code title={data.execution_id}>{data.execution_id}</code>
        </div>
      </div>

      {data.error_message && (
        <div className="banner-inline err">{data.error_message}</div>
      )}

      <div className="exec-txn-detail-chain-note">
        Full execution chain — first node to last node. The selected transaction is highlighted
        on its step card.
      </div>

      <ExecutionTransaction executionId={id} focusRequest={data} />
    </div>
  )
}
