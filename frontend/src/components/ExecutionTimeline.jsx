// ExecutionTimeline (Phase 13): a horizontal span chart of the run.
//
// Each step becomes one bar: left/width derived from started_at +
// duration_ms relative to the run window; colour by status; click to
// select the step in the debugger. A lane list sits underneath so the
// same component doubles as the compact step index.

import { useMemo, useState } from 'react'
import { computeSpans, totalSpanMs } from '../utils/debugger'

function fmt(ms) {
  if (ms == null) return ''
  if (ms < 1) return '0ms'
  if (ms < 1000) return `${Math.round(ms)}ms`
  return `${(ms / 1000).toFixed(2)}s`
}

const STATUS_CLASS = {
  success: 'ok',
  error: 'err',
  failed: 'err',
  cancelled: 'cancel',
  skipped: 'skip',
  running: 'run',
  retry: 'run',
}

export default function ExecutionTimeline({ steps, selectedId, onSelect }) {
  const spans = useMemo(() => computeSpans(steps), [steps])
  const total = totalSpanMs(spans)
  const [limit, setLimit] = useState(150)
  const visibleSpans = spans.slice(0, limit)

  if (!spans.length) {
    return <p className="hint">No completed steps yet — the timeline fills in live as nodes finish.</p>
  }

  return (
    <div className="exec-timeline">
      <div className="tl-ruler">
        <span>0</span>
        <span className="tl-total">{fmt(total)} total</span>
      </div>
      {visibleSpans.map(({ step, leftPct, widthPct }, index) => {
        const cls = STATUS_CLASS[step.status] || 'idle'
        const selected = selectedId != null && step.node_id === selectedId
        return (
          <button
            // Per-record loop steps share node_id; include the position so
            // React does not warn about (and mis-reconcile) duplicate keys.
            key={`${step.node_id}-${step.item_index ?? index}`}
            type="button"
            className={`tl-row ${selected ? 'selected' : ''}`}
            title={`${step.node_id} · ${step.status} · ${fmt(step.duration_ms)}${step.retries ? ` · ${step.retries} retries` : ''}`}
            onClick={() => onSelect?.(step)}
          >
            <span className="tl-label" title={step.node_id}>{step._name || step.node_id}</span>
            <span className="tl-track">
              <span
                className={`tl-bar bar-${cls}${step.retries ? ' had-retries' : ''}`}
                style={{ left: `${leftPct}%`, width: `${widthPct}%` }}
              />
            </span>
            <span className="tl-duration">{fmt(step.duration_ms)}</span>
          </button>
        )
      })}
      {spans.length > visibleSpans.length && (
        <button
          type="button"
          className="ghost small"
          style={{ marginTop: 8, width: '100%' }}
          onClick={() => setLimit((value) => value + 150)}
        >
          Show more ({spans.length - visibleSpans.length})
        </button>
      )}
    </div>
  )
}
