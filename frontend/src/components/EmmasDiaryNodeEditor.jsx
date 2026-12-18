import { useEffect, useMemo, useRef, useState } from 'react'
import MappingField from './MappingField'
import {
  EMMAS_DIARY_ENVIRONMENT_OPTIONS,
  EMMAS_DIARY_METHOD_OPTIONS,
  EMMAS_DIARY_OPERATION,
  EMMAS_DIARY_PRODUCT_FIELD_SUGGESTIONS,
  emmasDiaryUrlForEnvironment,
  normalizeEmmasDiaryEnvironment,
  normalizeEmmasDiaryFields,
} from '../utils/emmasDiary'

let emmasFieldRowSequence = 0

function nextFieldRowId() {
  emmasFieldRowSequence += 1
  return `emmas-field-${emmasFieldRowSequence}`
}

function rowsFromFields(value) {
  return Object.entries(normalizeEmmasDiaryFields(value)).map(([name, fieldValue]) => ({
    id: nextFieldRowId(),
    name,
    value:
      fieldValue == null
        ? ''
        : typeof fieldValue === 'object'
          ? JSON.stringify(fieldValue)
          : String(fieldValue),
  }))
}

function fieldsFromRows(rows) {
  const out = {}
  for (const row of rows) {
    const name = String(row.name || '').trim()
    if (name) out[name] = row.value ?? ''
  }
  return out
}

export default function EmmasDiaryNodeEditor({
  node,
  onParamsChange,
  mapping = [],
  onPreview,
}) {
  // Keep the callback in a ref so the auto-sync effect never re-fires just
  // because the parent re-rendered with a fresh closure.
  const updateParamsRef = useRef(onParamsChange)
  updateParamsRef.current = onParamsChange
  const params = node?.parameters || {}
  const paramsRef = useRef(params)
  paramsRef.current = params
  const environment = normalizeEmmasDiaryEnvironment(params.environment)
  const url = emmasDiaryUrlForEnvironment(environment)
  const operation = EMMAS_DIARY_OPERATION
  const apiKey = params.api_key ?? ''

  const normalizedFields = useMemo(
    () => normalizeEmmasDiaryFields(params.fields),
    [params.fields],
  )
  const fieldsSignature = JSON.stringify(normalizedFields)
  const [rows, setRows] = useState(() => rowsFromFields(normalizedFields))
  const lastNodeIdRef = useRef(node?.id)
  const lastEmittedFieldsRef = useRef(fieldsSignature)

  // Sync structured field rows when switching nodes or when an external edit
  // changes params.fields (AI assist, history restore, ...).
  useEffect(() => {
    const nodeChanged = lastNodeIdRef.current !== node?.id
    if (nodeChanged) {
      lastNodeIdRef.current = node?.id
      lastEmittedFieldsRef.current = fieldsSignature
      setRows(rowsFromFields(normalizedFields))
      return
    }
    if (lastEmittedFieldsRef.current !== fieldsSignature) {
      lastEmittedFieldsRef.current = fieldsSignature
      setRows(rowsFromFields(normalizedFields))
    }
  }, [node?.id, fieldsSignature, normalizedFields])

  // Keep the derived defaults in sync so environment -> URL autofill always
  // matches what the connector sends, including nodes created before this
  // editor existed.
  useEffect(() => {
    if (!node?.id) return
    const currentParams = paramsRef.current
    const next = {}
    if (currentParams.environment !== environment) next.environment = environment
    if (currentParams.operation !== operation) next.operation = operation
    if (currentParams.url !== url) next.url = url
    if (Object.keys(next).length > 0) {
      updateParamsRef.current({ ...currentParams, ...next })
    }
  }, [node?.id, params.environment, params.operation, params.url, environment, operation, url])

  function handleEnvironmentChange(nextEnvironment) {
    const normalized = normalizeEmmasDiaryEnvironment(nextEnvironment)
    onParamsChange({
      ...params,
      environment: normalized,
      operation,
      url: emmasDiaryUrlForEnvironment(normalized),
    })
  }

  function handleMethodChange(nextMethod) {
    onParamsChange({ ...params, operation: nextMethod || EMMAS_DIARY_OPERATION })
  }

  function handleApiKeyChange(nextValue) {
    onParamsChange({ ...params, api_key: nextValue ?? '' })
  }

  function commitRows(nextRows) {
    setRows(nextRows)
    const fields = fieldsFromRows(nextRows)
    lastEmittedFieldsRef.current = JSON.stringify(fields)
    onParamsChange({ ...params, fields })
  }

  function updateRowName(id, name) {
    commitRows(rows.map((row) => (row.id === id ? { ...row, name } : row)))
  }

  function updateRowValue(id, value) {
    commitRows(rows.map((row) => (row.id === id ? { ...row, value } : row)))
  }

  function removeRow(id) {
    commitRows(rows.filter((row) => row.id !== id))
  }

  function addRow() {
    const nextRows = [...rows, { id: nextFieldRowId(), name: '', value: '' }]
    setRows(nextRows)
  }

  return (
    <div
      className="emmas-diary-editor"
      data-testid="emmas-diary-editor"
      style={{ display: 'flex', flexDirection: 'column', gap: 14 }}
    >
      {/* 1. Environment */}
      <div className="dncp-field-wrapper" data-testid="emmas-field-environment">
        <label className="dncp-field-label" htmlFor="emmas-input-environment">
          Environment
        </label>
        <select
          id="emmas-input-environment"
          className="dncp-input"
          value={environment}
          onChange={(event) => handleEnvironmentChange(event.target.value)}
          data-testid="emmas-environment-select"
        >
          {EMMAS_DIARY_ENVIRONMENT_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <span className="dncp-field-hint">Choose the Emma&apos;s Diary environment.</span>
      </div>

      {/* 2. Method */}
      <div className="dncp-field-wrapper" data-testid="emmas-field-method">
        <label className="dncp-field-label" htmlFor="emmas-input-method">
          Method
        </label>
        <select
          id="emmas-input-method"
          className="dncp-input"
          value={operation}
          onChange={(event) => handleMethodChange(event.target.value)}
          data-testid="emmas-method-select"
        >
          {EMMAS_DIARY_METHOD_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
        <span className="dncp-field-hint">Emma&apos;s Diary API method.</span>
      </div>

      {/* 3. URL (auto-filled from environment) */}
      <div className="dncp-field-wrapper" data-testid="emmas-field-url">
        <label className="dncp-field-label" htmlFor="emmas-input-url">
          URL
        </label>
        <input
          id="emmas-input-url"
          className="dncp-input"
          type="text"
          value={url}
          readOnly
          aria-readonly="true"
          data-testid="emmas-url-input"
        />
        <span className="dncp-field-hint">Auto-filled from the selected environment.</span>
      </div>

      {/* 4. API Key */}
      <div className="dncp-field-wrapper" data-testid="emmas-field-api_key">
        <label className="dncp-field-label" htmlFor="emmas-input-api_key">
          API Key
        </label>
        <MappingField
          id="emmas-input-api_key"
          schema={{
            title: '',
            format: 'password',
            placeholder: 'AuthKey or {{ $env.EMMAS_DIARY_API_KEY }}',
          }}
          value={apiKey}
          onChange={handleApiKeyChange}
          path="api_key"
          mapping={mapping}
          onPreview={onPreview}
          showLabel={false}
        />
        <span className="dncp-field-hint">
          Sent in the AuthKey header. Prefer
          {' '}
          <code>{'{{ $env.EMMAS_DIARY_API_KEY }}'}</code>
          {' '}to avoid saving the key in workflow JSON.
        </span>
      </div>

      {/* 5. Fields */}
      <div className="dncp-field-wrapper" data-testid="emmas-field-fields">
        <div className="dncp-field-label-row">
          <label className="dncp-field-label">
            Fields
            <span className="dncp-required-mark">*</span>
          </label>
        </div>
        <span className="dncp-field-hint">
          Product fields sent to pushproducts. Map values from upstream nodes or
          enter expressions such as {'{{ $json.ProductMerchantID }}'}.
        </span>
        <datalist id="emmas-diary-product-field-names">
          {EMMAS_DIARY_PRODUCT_FIELD_SUGGESTIONS.map((name) => (
            <option key={name} value={name} />
          ))}
        </datalist>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {rows.length === 0 && (
            <div className="dncp-field-hint" data-testid="emmas-fields-empty">
              No fields mapped yet. Add a field to build the product payload.
            </div>
          )}
          {rows.map((row, index) => (
            <div
              key={row.id}
              data-testid={`emmas-field-row-${index}`}
              style={{
                display: 'grid',
                gridTemplateColumns: 'minmax(130px, 1fr) minmax(170px, 1.5fr) 32px',
                gap: 6,
                alignItems: 'start',
              }}
            >
              <input
                className="dncp-input"
                list="emmas-diary-product-field-names"
                value={row.name}
                onChange={(event) => updateRowName(row.id, event.target.value)}
                placeholder="Field name"
                aria-label={`Field ${index + 1} name`}
              />
              <MappingField
                schema={{ title: '', placeholder: 'Value or {{ $json.field }}' }}
                value={row.value}
                onChange={(nextValue) => updateRowValue(row.id, nextValue ?? '')}
                path={`fields.${row.name || index}`}
                mapping={mapping}
                onPreview={onPreview}
                showLabel={false}
              />
              <button
                type="button"
                className="ghost small"
                onClick={() => removeRow(row.id)}
                title="Remove field"
                aria-label={`Remove field ${index + 1}`}
                style={{
                  width: 32,
                  height: 32,
                  padding: 0,
                  display: 'inline-flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                }}
              >
                <svg
                  width="12"
                  height="12"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2"
                >
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>
          ))}
        </div>
        <button
          type="button"
          className="ghost small"
          onClick={addRow}
          data-testid="emmas-add-field"
          style={{ alignSelf: 'flex-start' }}
        >
          + Add field
        </button>
      </div>
    </div>
  )
}
