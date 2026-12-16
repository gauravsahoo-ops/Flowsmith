import { useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { api } from '../api'
import { scheduleParamsFromRecommendation, validateScheduleRules } from '../utils/scheduleRules'
import { NodeIcon } from './NodeIcons'
import ScheduleTriggerEditor from './ScheduleTriggerEditor'

const TRIGGER_COLORS = {
  schedule: '#34d399',
  webhook: '#60a5fa',
  form_trigger: '#c084fc',
  chat_trigger: '#fbbf24',
  error_trigger: '#f87171',
}

function triggerColor(type) {
  return TRIGGER_COLORS[type] || '#34d399'
}

function Spinner() {
  return (
    <span
      aria-hidden="true"
      style={{
        width: 15,
        height: 15,
        borderRadius: '50%',
        border: '2px solid rgba(255,255,255,0.25)',
        borderTopColor: '#fff',
        display: 'inline-block',
        animation: 'activationSpin 0.8s linear infinite',
      }}
    />
  )
}

function TriggerMark({ type, size = 38, muted = false }) {
  const color = muted ? '#94a3b8' : triggerColor(type)
  return (
    <span
      style={{
        width: size,
        height: size,
        borderRadius: 10,
        display: 'inline-grid',
        placeItems: 'center',
        flexShrink: 0,
        background: muted ? 'rgba(148,163,184,0.08)' : `${color}18`,
        border: `1px solid ${muted ? 'rgba(148,163,184,0.18)' : `${color}40`}`,
      }}
    >
      <NodeIcon type={type} size={Math.round(size * 0.56)} color={color} />
    </span>
  )
}

export default function ActivationTriggerModal({
  open,
  workflowId,
  workflowName,
  readiness = null,
  onClose,
  onActivated,
}) {
  const [data, setData] = useState(readiness)
  const [selectedType, setSelectedType] = useState(null)
  const [scheduleParams, setScheduleParams] = useState(null)
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState(null)
  const panelRef = useRef(null)

  useEffect(() => {
    if (!open) return
    setError(null)
    setBusy(false)
    setScheduleParams(null)
    if (readiness) {
      setData(readiness)
      setLoading(false)
      return
    }
    let active = true
    setLoading(true)
    setData(null)
    api.getActivationReadiness(workflowId)
      .then((result) => {
        if (!active) return
        setData(result)
        setLoading(false)
      })
      .catch((err) => {
        if (!active) return
        setError(err?.detail?.message || err?.message || 'Could not load trigger recommendations.')
        setLoading(false)
      })
    return () => { active = false }
  }, [open, workflowId, readiness])

  const recommendations = useMemo(
    () => (Array.isArray(data?.recommended_triggers) ? data.recommended_triggers : []),
    [data],
  )
  const scheduleRecommendation = useMemo(
    () => recommendations.find((item) => item.type === 'schedule') || null,
    [recommendations],
  )
  const activeScheduleParams = useMemo(
    () => scheduleParams || scheduleParamsFromRecommendation(scheduleRecommendation?.parameters),
    [scheduleParams, scheduleRecommendation],
  )

  useEffect(() => {
    if (!open || !recommendations.length) return
    setSelectedType((current) => (
      recommendations.some((item) => item.type === current)
        ? current
        : recommendations[0].type
    ))
  }, [open, recommendations])

  useEffect(() => {
    if (!open) return
    const onKey = (event) => {
      if (event.key === 'Escape' && !busy) onClose?.()
    }
    window.addEventListener('keydown', onKey)
    const frame = requestAnimationFrame(() => panelRef.current?.focus())
    return () => {
      window.removeEventListener('keydown', onKey)
      cancelAnimationFrame(frame)
    }
  }, [open, busy, onClose])

  if (!open) return null

  const chosen = recommendations.find((item) => item.type === selectedType) || recommendations[0] || null
  const featured = recommendations.find((item) => item.recommended) || recommendations[0] || null
  const alternatives = recommendations.filter((item) => item.type !== featured?.type)

  async function handleAddAndActivate() {
    if (!chosen || busy) return
    let schedulePayload = null
    if (chosen.type === 'schedule') {
      const issue = validateScheduleRules(activeScheduleParams.rules)
      if (issue) {
        setError(issue)
        return
      }
      schedulePayload = {
        rules: activeScheduleParams.rules.map((rule) => (
          rule.interval === 'cron'
            ? {
              id: rule.id,
              interval: 'cron',
              cron: String(rule.cron || '').trim(),
              timezone: rule.timezone || 'UTC',
              collapsed: Boolean(rule.collapsed),
            }
            : {
              id: rule.id,
              interval: rule.interval,
              value: Number(rule.value),
              timezone: rule.timezone || 'UTC',
              collapsed: Boolean(rule.collapsed),
            }
        )),
      }
    }
    setBusy(true)
    setError(null)
    try {
      const result = schedulePayload
        ? await api.addActivationTrigger(workflowId, chosen.type, schedulePayload)
        : await api.addActivationTrigger(workflowId, chosen.type)
      onActivated?.(result)
    } catch (err) {
      setError(err?.detail?.message || err?.message || 'Could not add the trigger.')
      setBusy(false)
    }
  }

  const titleId = 'activation-trigger-title'
  const canChoose = recommendations.length > 0 && !data?.can_activate

  return createPortal(
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1400,
        background: 'rgba(2, 6, 10, 0.72)',
        backdropFilter: 'blur(4px)',
        WebkitBackdropFilter: 'blur(4px)',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        padding: 20,
      }}
      onMouseDown={(event) => {
        if (event.target === event.currentTarget && !busy) onClose?.()
      }}
    >
      <style>{`
        @keyframes activationSpin { to { transform: rotate(360deg); } }
        @keyframes activationIn {
          from { opacity: 0; transform: translateY(10px) scale(0.985); }
          to { opacity: 1; transform: translateY(0) scale(1); }
        }
        @media (max-width: 640px) {
          .activation-trigger-panel { padding: 20px !important; }
          .activation-trigger-alts { grid-template-columns: 1fr !important; }
        }
      `}</style>
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className="activation-trigger-panel"
        style={{
          width: 'min(680px, 96vw)',
          maxHeight: '90vh',
          overflowY: 'auto',
          borderRadius: 18,
          border: '1px solid rgba(255,255,255,0.12)',
          background: 'linear-gradient(180deg, rgba(20,28,39,0.99) 0%, rgba(10,14,20,0.99) 100%)',
          boxShadow: '0 32px 90px rgba(0,0,0,0.72), 0 0 0 1px rgba(255,255,255,0.04)',
          padding: 26,
          color: '#f8fafc',
          animation: 'activationIn 0.2s cubic-bezier(0.16, 1, 0.3, 1)',
        }}
      >
        <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 18 }}>
          <div style={{ display: 'flex', gap: 14, minWidth: 0 }}>
            <span
              style={{
                width: 42,
                height: 42,
                borderRadius: 12,
                display: 'grid',
                placeItems: 'center',
                flexShrink: 0,
                background: 'rgba(16,185,129,0.12)',
                border: '1px solid rgba(16,185,129,0.28)',
                color: '#34d399',
              }}
            >
              <svg width="21" height="21" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
              </svg>
            </span>
            <div style={{ minWidth: 0 }}>
              <h2 id={titleId} style={{ margin: 0, fontSize: 19, lineHeight: 1.25, fontWeight: 700, letterSpacing: '-0.02em' }}>
                Add a trigger to activate
              </h2>
              <p style={{ margin: '7px 0 0', fontSize: 13, lineHeight: 1.55, color: '#94a3b8' }}>
                <strong style={{ color: '#e2e8f0', fontWeight: 600 }}>{workflowName || 'This workflow'}</strong>{' '}
                can only run manually until it has an event trigger. Pick the trigger that fits best.
              </p>
            </div>
          </div>
          <button
            type="button"
            onClick={() => { if (!busy) onClose?.() }}
            disabled={busy}
            aria-label="Close"
            style={{
              width: 30, height: 30, borderRadius: 8, border: '1px solid transparent',
              background: 'transparent', color: '#94a3b8', cursor: busy ? 'not-allowed' : 'pointer',
              fontSize: 18, lineHeight: 1, flexShrink: 0,
            }}
          >
            ×
          </button>
        </div>

        <div
          style={{
            display: 'flex', alignItems: 'center', gap: 8, marginTop: 16,
            padding: '9px 12px', borderRadius: 9,
            border: '1px solid rgba(96,165,250,0.18)', background: 'rgba(96,165,250,0.06)',
            color: '#bfdbfe', fontSize: 12, lineHeight: 1.5,
          }}
        >
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" style={{ flexShrink: 0 }}>
            <polygon points="5 3 19 12 5 21 5 3" />
          </svg>
          <span>Manual runs stay available. The trigger is only for automatic runs.</span>
        </div>

        {loading && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '28px 0 18px', color: '#94a3b8', fontSize: 13 }}>
            <Spinner />
            <span>Analyzing this workflow.</span>
          </div>
        )}

        {!loading && error && !data && (
          <div style={{ marginTop: 18, padding: '12px 14px', borderRadius: 10, border: '1px solid rgba(239,68,68,0.28)', background: 'rgba(239,68,68,0.08)', color: '#fecaca', fontSize: 13, lineHeight: 1.5 }}>
            {error}
          </div>
        )}

        {!loading && data?.can_activate && (
          <div style={{ marginTop: 18, padding: '12px 14px', borderRadius: 10, border: '1px solid rgba(16,185,129,0.25)', background: 'rgba(16,185,129,0.08)', color: '#a7f3d0', fontSize: 13, lineHeight: 1.5 }}>
            This workflow already has an activation trigger. Close this dialog and switch it active again.
          </div>
        )}

        {!loading && canChoose && (
          <>
            <div style={{ marginTop: 22, marginBottom: 9, display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
              <span style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '0.11em', textTransform: 'uppercase', color: '#64748b' }}>
                Smart recommendation
              </span>
              <span style={{ fontSize: 11, color: '#64748b' }}>Based on this workflow</span>
            </div>

            {featured && (
              <button
                type="button"
                onClick={() => setSelectedType(featured.type)}
                aria-pressed={selectedType === featured.type}
                style={{
                  width: '100%', textAlign: 'left', cursor: 'pointer',
                  display: 'flex', alignItems: 'flex-start', gap: 14,
                  padding: 16, borderRadius: 12,
                  border: `1px solid ${selectedType === featured.type ? 'rgba(16,185,129,0.55)' : 'rgba(255,255,255,0.10)'}`,
                  background: selectedType === featured.type
                    ? 'linear-gradient(180deg, rgba(16,185,129,0.14) 0%, rgba(16,185,129,0.05) 100%)'
                    : 'rgba(255,255,255,0.025)',
                  color: 'inherit',
                  transition: 'border-color 0.15s ease, background 0.15s ease',
                }}
              >
                <TriggerMark type={featured.type} />
                <span style={{ flex: 1, minWidth: 0 }}>
                  <span style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <strong style={{ fontSize: 14, fontWeight: 650 }}>{featured.label}</strong>
                    <span style={{ fontSize: 9.5, fontWeight: 700, letterSpacing: '0.05em', textTransform: 'uppercase', color: '#6ee7b7', background: 'rgba(16,185,129,0.12)', border: '1px solid rgba(16,185,129,0.28)', borderRadius: 999, padding: '2px 7px' }}>
                      Best match
                    </span>
                    <span style={{ fontSize: 10.5, color: '#64748b' }}>{featured.category}</span>
                  </span>
                  <span style={{ display: 'block', marginTop: 5, fontSize: 12.5, lineHeight: 1.5, color: '#94a3b8' }}>
                    {featured.description}
                  </span>
                  <span style={{ display: 'block', marginTop: 8, fontSize: 12, lineHeight: 1.55, color: '#cbd5e1' }}>
                    {featured.reason}
                  </span>
                </span>
                <span
                  aria-hidden="true"
                  style={{
                    width: 18, height: 18, borderRadius: '50%', flexShrink: 0, marginTop: 2,
                    border: selectedType === featured.type ? '5px solid #10b981' : '1.5px solid #475569',
                    background: selectedType === featured.type ? '#0b0f14' : 'transparent',
                  }}
                />
              </button>
            )}

            {alternatives.length > 0 && (
              <>
                <div style={{ marginTop: 18, marginBottom: 9, fontSize: 10.5, fontWeight: 700, letterSpacing: '0.11em', textTransform: 'uppercase', color: '#64748b' }}>
                  Other good options
                </div>
                <div className="activation-trigger-alts" style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10 }}>
                  {alternatives.map((item) => {
                    const selected = selectedType === item.type
                    return (
                      <button
                        key={item.type}
                        type="button"
                        onClick={() => setSelectedType(item.type)}
                        aria-pressed={selected}
                        style={{
                          textAlign: 'left', cursor: 'pointer', display: 'flex', alignItems: 'flex-start', gap: 11,
                          padding: 13, borderRadius: 11,
                          border: `1px solid ${selected ? 'rgba(96,165,250,0.5)' : 'rgba(255,255,255,0.09)'}`,
                          background: selected ? 'rgba(96,165,250,0.09)' : 'rgba(255,255,255,0.02)',
                          color: 'inherit', transition: 'border-color 0.15s ease, background 0.15s ease',
                        }}
                      >
                        <TriggerMark type={item.type} size={32} muted={!selected} />
                        <span style={{ flex: 1, minWidth: 0 }}>
                          <span style={{ display: 'block', fontSize: 12.8, fontWeight: 650 }}>{item.label}</span>
                          <span style={{ display: 'block', marginTop: 4, fontSize: 11.5, lineHeight: 1.45, color: '#94a3b8' }}>
                            {item.description}
                          </span>
                          <span style={{ display: 'block', marginTop: 6, fontSize: 10.5, color: selected ? '#93c5fd' : '#64748b' }}>
                            {item.category}
                          </span>
                        </span>
                      </button>
                    )
                  })}
                </div>
              </>
            )}

            {chosen?.type === 'schedule' && (
              <div
                style={{
                  marginTop: 18,
                  padding: 16,
                  borderRadius: 12,
                  border: '1px solid rgba(52, 211, 153, 0.24)',
                  background: 'linear-gradient(180deg, rgba(16,185,129,0.08) 0%, rgba(255,255,255,0.015) 100%)',
                }}
              >
                <div style={{ marginBottom: 12 }}>
                  <div style={{ fontSize: 10.5, fontWeight: 700, letterSpacing: '0.11em', textTransform: 'uppercase', color: '#6ee7b7' }}>
                    Schedule
                  </div>
                  <div style={{ marginTop: 5, fontSize: 12.5, lineHeight: 1.5, color: '#94a3b8' }}>
                    Set the interval, time, or custom cron expression here and preview the next runs. These settings are saved with the trigger when you activate.
                  </div>
                </div>
                <ScheduleTriggerEditor
                  embedded
                  confirmRemove={false}
                  node={{ id: 'activation-schedule', type: 'schedule', parameters: activeScheduleParams }}
                  onParamsChange={(next) => {
                    setScheduleParams(next)
                    if (error) setError(null)
                  }}
                />
              </div>
            )}
          </>
        )}

        {error && data && (
          <div style={{ marginTop: 16, padding: '10px 12px', borderRadius: 9, border: '1px solid rgba(239,68,68,0.28)', background: 'rgba(239,68,68,0.08)', color: '#fecaca', fontSize: 12.5, lineHeight: 1.5 }}>
            {error}
          </div>
        )}

        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 14, marginTop: 22, paddingTop: 16, borderTop: '1px solid rgba(255,255,255,0.07)', flexWrap: 'wrap' }}>
          <span style={{ fontSize: 11.5, lineHeight: 1.5, color: '#64748b', maxWidth: 320 }}>
            Adds the trigger, saves a new version, and arms it immediately.
            {chosen?.type === 'schedule' ? ' Runs on the schedule configured above.' : ''}
          </span>
          <span style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <button
              type="button"
              className="ghost"
              onClick={() => { if (!busy) onClose?.() }}
              disabled={busy}
              style={{ height: 34, padding: '0 14px' }}
            >
              Keep manual only
            </button>
            <button
              type="button"
              className="primary"
              onClick={handleAddAndActivate}
              disabled={!chosen || busy}
              style={{ height: 34, padding: '0 15px', display: 'inline-flex', alignItems: 'center', gap: 8, whiteSpace: 'nowrap' }}
            >
              {busy ? <Spinner /> : (
                <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <polygon points="13 2 3 14 12 14 11 22 21 10 12 10 13 2" />
                </svg>
              )}
              {busy ? 'Arming trigger.' : `Add ${chosen?.label || 'trigger'} & activate`}
            </button>
          </span>
        </div>
      </div>
    </div>,
    document.body,
  )
}
