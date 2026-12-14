// AI assist for a single node: suggest a field mapping, one expression, or a
// full parameter set. Every surface is suggestion-only - the user reviews the
// result and applies it as a normal edit, so the usual save/validation path
// still governs what reaches the workflow.

import React, { useEffect, useRef, useState } from 'react'
import { api } from '../api'
import {
  formatPreviewValue,
  hasMappingTargets,
  mergeMappingParameters,
  mergeSuggestedParameters,
} from '../utils/nodeAiAssist'
import './NodeAIAssist.css'

const MODES = [
  { id: 'mapping', label: 'Map fields' },
  { id: 'expression', label: 'Expression' },
  { id: 'config', label: 'Configure' },
]

function Issues({ issues }) {
  const rows = (issues || []).filter((issue) => issue && (issue.message || issue.code))
  if (!rows.length) return null
  return (
    <ul className="naa-issues" aria-label="Validation findings">
      {rows.map((issue, index) => (
        <li
          key={`${issue.code || 'issue'}-${index}`}
          className={`naa-issue ${issue.severity === 'error' ? 'naa-issue-error' : 'naa-issue-warn'}`}
        >
          {issue.message || issue.code}
        </li>
      ))}
    </ul>
  )
}

export default function NodeAIAssist({
  node,
  workflowId,
  operation = '',
  defaultOpen = false,
  onApplyParameters,
  onInsertExpression,
}) {
  const [open, setOpen] = useState(Boolean(defaultOpen))
  const [mode, setMode] = useState('mapping')
  const [intent, setIntent] = useState('')
  const [description, setDescription] = useState('')
  const [configIntent, setConfigIntent] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [mappingResult, setMappingResult] = useState(null)
  const [expressionResult, setExpressionResult] = useState(null)
  const [configResult, setConfigResult] = useState(null)
  const requestRef = useRef(0)

  useEffect(() => {
    requestRef.current += 1
    setMappingResult(null)
    setExpressionResult(null)
    setConfigResult(null)
    setError('')
    setNotice('')
    setBusy(false)
  }, [node?.id])

  const params = node?.parameters && typeof node.parameters === 'object' ? node.parameters : {}
  const canUseWorkflow = Boolean(workflowId && node?.id)
  const canMapFields = hasMappingTargets(params)

  if (!node) return null

  async function runMapping() {
    if (!canUseWorkflow) {
      setError('Save the workflow before asking AI to map fields.')
      return
    }
    setBusy(true)
    setError('')
    setNotice('')
    const seq = ++requestRef.current
    try {
      const result = await api.suggestMapping({
        workflow_id: workflowId,
        node_id: node.id,
        intent,
      })
      if (seq !== requestRef.current) return
      setMappingResult(result)
    } catch (err) {
      if (seq !== requestRef.current) return
      setError(
        err?.status === 404
          ? 'Save the workflow before asking AI to map fields.'
          : err?.message || 'Field mapping suggestion failed.'
      )
    } finally {
      if (seq === requestRef.current) setBusy(false)
    }
  }

  async function runExpression() {
    setBusy(true)
    setError('')
    setNotice('')
    const seq = ++requestRef.current
    try {
      const result = await api.suggestExpression({
        description,
        workflow_id: canUseWorkflow ? workflowId : undefined,
        node_id: canUseWorkflow ? node.id : undefined,
      })
      if (seq !== requestRef.current) return
      setExpressionResult(result)
    } catch (err) {
      if (seq !== requestRef.current) return
      setError(
        err?.status === 404
          ? 'Save the workflow before asking AI for an expression.'
          : err?.message || 'Expression suggestion failed.'
      )
    } finally {
      if (seq === requestRef.current) setBusy(false)
    }
  }

  async function runConfig() {
    setBusy(true)
    setError('')
    setNotice('')
    const seq = ++requestRef.current
    try {
      const result = await api.suggestNodeConfig({
        node_type: node.type,
        operation: operation || undefined,
        intent: configIntent,
      })
      if (seq !== requestRef.current) return
      setConfigResult(result)
    } catch (err) {
      if (seq !== requestRef.current) return
      setError(err?.message || 'Configuration suggestion failed.')
    } finally {
      if (seq === requestRef.current) setBusy(false)
    }
  }

  const mappingEntries = Object.entries(mappingResult?.mapping || {})
  const mappingErrorFields = new Set(
    (mappingResult?.issues || [])
      .filter((issue) => issue?.severity === 'error' && issue?.field)
      .map((issue) => issue.field)
  )
  const applicableMapping = Object.fromEntries(
    mappingEntries.filter(([field]) => !mappingErrorFields.has(field))
  )
  const mappingHasUnscopedError = (mappingResult?.issues || []).some(
    (issue) => issue?.severity === 'error' && !issue?.field
  )

  function applyMapping() {
    if (!Object.keys(applicableMapping).length) return
    const next = mergeMappingParameters(params, applicableMapping)
    onApplyParameters?.(next)
    setNotice('Mapping applied. Review the parameters and save the workflow.')
  }

  function applyConfig() {
    if (!configResult?.parameters || configResult.ok === false) return
    const next = mergeSuggestedParameters(params, configResult.parameters)
    onApplyParameters?.(next)
    setNotice('Suggested parameters applied. Review them and save the workflow.')
  }

  function insertExpression() {
    if (!expressionResult?.expression || expressionResult.ok === false) return
    const inserted = onInsertExpression?.(expressionResult.expression)
    setNotice(
      inserted
        ? 'Expression inserted into the focused parameter field.'
        : 'No parameter field is focused - the expression was copied instead.'
    )
  }

  function copyExpression() {
    if (!expressionResult?.expression) return
    navigator.clipboard?.writeText(expressionResult.expression).then(
      () => setNotice('Expression copied to the clipboard.'),
      () => setNotice('Could not copy the expression.')
    )
  }

  return (
    <section className="naa-container" aria-label="AI Assist" aria-busy={busy}>
      <button
        type="button"
        className="naa-header"
        aria-expanded={open}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="naa-title">
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" aria-hidden="true">
            <path d="m12 3 1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3Z" />
            <path d="M5 17.5 5.8 19l1.5.8-1.5.8L5 22l-.8-1.4-1.5-.8 1.5-.8L5 17.5Z" />
          </svg>
          AI Assist
        </span>
        <span className="naa-subtitle">Suggestions only</span>
        <span className="naa-chevron" aria-hidden="true">{open ? '−' : '+'}</span>
      </button>

      {open && (
        <div className="naa-body">
          <div className="naa-tabs" role="tablist" aria-label="AI assist modes">
            {MODES.map((item) => (
              <button
                key={item.id}
                type="button"
                role="tab"
                aria-selected={mode === item.id}
                className={`naa-tab ${mode === item.id ? 'active' : ''}`}
                onClick={() => {
                  setMode(item.id)
                  setError('')
                  setNotice('')
                }}
              >
                {item.label}
              </button>
            ))}
          </div>

          <p className="naa-hint">Uses your configured LLM credential. Nothing is saved until you apply and save.</p>

          {error && <p className="naa-error" role="alert">{error}</p>}
          {notice && <p className="naa-notice" role="status">{notice}</p>}

          {mode === 'mapping' && (
            <>
              <label className="naa-label" htmlFor="naa-mapping-intent">What should this step do with the data?</label>
              <input
                id="naa-mapping-intent"
                className="naa-input"
                value={intent}
                onChange={(event) => setIntent(event.target.value)}
                placeholder="e.g. map the customer name and email"
              />
              {!canUseWorkflow && (
                <p className="naa-warn">Save the workflow before using field mapping.</p>
              )}
              {canUseWorkflow && !canMapFields && (
                <p className="naa-warn">Add at least one target parameter or field first.</p>
              )}
              <div className="naa-actions">
                <button
                  type="button"
                  className="naa-btn naa-btn-primary"
                  onClick={runMapping}
                  disabled={busy || !canUseWorkflow || !canMapFields}
                >
                  {busy ? 'Thinking…' : 'Suggest mapping'}
                </button>
              </div>

              {mappingResult && (
                <div className="naa-result">
                  {mappingResult.explanation && <p className="naa-explanation">{mappingResult.explanation}</p>}
                  {mappingEntries.length > 0 ? (
                    <div className="naa-mapping">
                      {mappingEntries.map(([field, expression]) => (
                        <div className="naa-mapping-row" key={field}>
                          <code className="naa-target">{field}</code>
                          <span className="naa-arrow" aria-hidden="true">←</span>
                          <code className="naa-expression">{expression}</code>
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="naa-hint">No mapping was proposed.</p>
                  )}
                  {Array.isArray(mappingResult.source_fields) && mappingResult.source_fields.length === 0 && (
                    <p className="naa-warn">No upstream sample data was found. Run the previous step, then try again.</p>
                  )}
                  <Issues issues={mappingResult.issues} />
                  <div className="naa-actions">
                    <button
                      type="button"
                      className="naa-btn naa-btn-primary"
                      onClick={applyMapping}
                      disabled={busy || mappingHasUnscopedError || Object.keys(applicableMapping).length === 0}
                    >
                      Apply mapping
                    </button>
                    <button type="button" className="naa-btn" onClick={() => setMappingResult(null)}>
                      Dismiss
                    </button>
                  </div>
                </div>
              )}
            </>
          )}

          {mode === 'expression' && (
            <>
              <label className="naa-label" htmlFor="naa-expression-description">Describe the value you need</label>
              <input
                id="naa-expression-description"
                className="naa-input"
                value={description}
                onChange={(event) => setDescription(event.target.value)}
                placeholder="e.g. uppercase the company name"
              />
              <p className="naa-hint">Click the parameter field you want to fill first. The expression is validated and previewed against upstream data.</p>
              <div className="naa-actions">
                <button
                  type="button"
                  className="naa-btn naa-btn-primary"
                  onClick={runExpression}
                  disabled={busy || description.trim().length < 3}
                >
                  {busy ? 'Thinking…' : 'Suggest expression'}
                </button>
              </div>

              {expressionResult && (
                <div className="naa-result">
                  {expressionResult.explanation && <p className="naa-explanation">{expressionResult.explanation}</p>}
                  <code className="naa-expression-block">{expressionResult.expression}</code>
                  {expressionResult.preview_value !== null && expressionResult.preview_value !== undefined && (
                    <p className="naa-preview">
                      Preview: <code>{formatPreviewValue(expressionResult.preview_value)}</code>
                    </p>
                  )}
                  <Issues issues={expressionResult.issues} />
                  <div className="naa-actions">
                    <button
                      type="button"
                      className="naa-btn naa-btn-primary"
                      onClick={insertExpression}
                      disabled={busy || expressionResult.ok === false}
                    >
                      Insert expression
                    </button>
                    <button type="button" className="naa-btn" onClick={copyExpression}>
                      Copy
                    </button>
                    <button type="button" className="naa-btn" onClick={() => setExpressionResult(null)}>
                      Dismiss
                    </button>
                  </div>
                </div>
              )}
            </>
          )}

          {mode === 'config' && (
            <>
              <label className="naa-label" htmlFor="naa-config-intent">Describe the configuration you want</label>
              <textarea
                id="naa-config-intent"
                className="naa-textarea"
                rows={3}
                value={configIntent}
                onChange={(event) => setConfigIntent(event.target.value)}
                placeholder="e.g. fetch the customer's open tickets from the last 30 days"
              />
              <div className="naa-actions">
                <button
                  type="button"
                  className="naa-btn naa-btn-primary"
                  onClick={runConfig}
                  disabled={busy || configIntent.trim().length === 0}
                >
                  {busy ? 'Thinking…' : 'Suggest parameters'}
                </button>
              </div>

              {configResult && (
                <div className="naa-result">
                  {configResult.explanation && <p className="naa-explanation">{configResult.explanation}</p>}
                  <pre className="naa-parameters">{JSON.stringify(configResult.parameters || {}, null, 2)}</pre>
                  <Issues issues={configResult.issues} />
                  <div className="naa-actions">
                    <button
                      type="button"
                      className="naa-btn naa-btn-primary"
                      onClick={applyConfig}
                      disabled={busy || configResult.ok === false}
                    >
                      Apply parameters
                    </button>
                    <button type="button" className="naa-btn" onClick={() => setConfigResult(null)}>
                      Dismiss
                    </button>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      )}
    </section>
  )
}
