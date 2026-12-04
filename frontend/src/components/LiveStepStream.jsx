// LiveStepStream: sequential, real-time execution steps.
//
// Each engine step is rendered as soon as its node.step event arrives, with
// inputs, outputs, status, duration, retry/item metadata and errors inline.
// The terminal trace fetch replaces this feed with the authoritative data.

import { useEffect, useMemo, useRef, useState } from 'react'
import { NodeIcon } from './NodeIcons'

function fmtTime(iso) {
  if (!iso) return ''
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function fmtDuration(ms) {
  if (ms == null || Number.isNaN(Number(ms))) return ''
  const value = Number(ms)
  if (value < 1000) return `${Math.round(value)}ms`
  return `${(value / 1000).toFixed(2)}s`
}

function statusLabel(status) {
  if (!status) return 'Unknown'
  return String(status).replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
}

function stepText(step) {
  try {
    return JSON.stringify({
      inputs: step.full_inputs ?? step.inputs,
      outputs: step.full_outputs ?? step.outputs,
      note: step.note,
      error: step.error,
    }).toLowerCase()
  } catch {
    return ''
  }
}

function PayloadBlock({ label, value }) {
  const text = useMemo(() => {
    if (value == null) return ''
    if (typeof value === 'string') return value
    try {
      return JSON.stringify(value, null, 2)
    } catch {
      return String(value)
    }
  }, [value])
  const [expanded, setExpanded] = useState(false)
  if (value == null) return null
  const limit = 1600
  const truncated = text.length > limit && !expanded
  return (
    <section className="live-step-payload">
      <div className="live-step-payload-head">
        <span>{label}</span>
        {text.length > limit && (
          <button type="button" className="ghost small" onClick={() => setExpanded((v) => !v)}>
            {expanded ? 'Collapse' : 'Show all'}
          </button>
        )}
      </div>
      <pre className="live-step-json">{truncated ? `${text.slice(0, limit)}\n…` : text}</pre>
    </section>
  )
}

function StepCard({ step, node, index }) {
  const name = node?.name || node?.display_name || step.node_id
  const status = step.status || 'running'
  const failed = status === 'failed' || status === 'error'
  return (
    <article className={`live-step-card status-${status}`}>
      <header className="live-step-head">
        <span className="live-step-index">{index + 1}</span>
        <span className="live-step-icon">
          <NodeIcon type={step.node_type || node?.type} icon={node?.icon} size={18} />
        </span>
        <strong className="live-step-name">{name}</strong>
        <span className={`live-step-status status-${status}`}>
          <span className="live-step-status-dot" />
          {statusLabel(status)}
        </span>
        <span className="live-step-duration">{fmtDuration(step.duration_ms)}</span>
        <span className="live-step-time">{fmtTime(step.started_at)}</span>
      </header>

      <div className="live-step-meta">
        <span>{step.node_type || node?.type || 'node'}</span>
        {step.attempts > 1 && <span>{step.attempts} attempts</span>}
        {step.retries > 0 && <span>{step.retries} retries</span>}
        {step.item_index != null && step.item_total != null && (
          <span>
            Record {step.item_index}/{step.item_total}
          </span>
        )}
        {step.trace_id && <code title={step.trace_id}>{step.trace_id}</code>}
      </div>

      {failed && step.error && (
        <div className="live-step-error">
          {step.error.message || step.error.error || JSON.stringify(step.error)}
        </div>
      )}

      <PayloadBlock label="Input" value={step.full_inputs ?? step.inputs} />
      <PayloadBlock label="Output" value={step.full_outputs ?? step.outputs} />

      {step.note && <p className="live-step-note">{step.note}</p>}
    </article>
  )
}

export default function LiveStepStream({ steps, nodeMap, search = '', running = false }) {
  const streamRef = useRef(null)
  const query = search.trim().toLowerCase()

  const visible = useMemo(() => {
    const all = (steps || []).map((step, index) => ({ step, index }))
    if (!query) return all
    return all.filter(({ step }) => {
      const node = nodeMap?.get?.(step.node_id)
      const name = node?.name || node?.display_name || step.node_id || ''
      return `${name} ${step.node_id} ${step.note || ''} ${stepText(step)}`.toLowerCase().includes(query)
    })
  }, [steps, nodeMap, query])

  useEffect(() => {
    const el = streamRef.current
    if (!el || !running) return
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120
    if (nearBottom) el.scrollTop = el.scrollHeight
  }, [visible.length, running])

  if (!steps?.length) {
    return (
      <div className="logs-empty-state">
        <span>No steps yet. Input, output and metadata appear here as each node finishes.</span>
      </div>
    )
  }

  if (!visible.length) {
    return (
      <div className="logs-empty-state">
        <span>No steps match “{search}”.</span>
      </div>
    )
  }

  return (
    <div ref={streamRef} className="live-step-stream" data-testid="live-step-stream">
      {visible.map(({ step, index }) => (
        <StepCard key={step.step_id || `${step.node_id}_${index}`} step={step} node={nodeMap?.get?.(step.node_id)} index={index} />
      ))}
    </div>
  )
}
