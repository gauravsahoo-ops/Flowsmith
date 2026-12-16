import { useEffect, useMemo, useState } from 'react'
import MappingInput from '../MappingField'
import SearchableSelect from '../SearchableSelect'
import { api } from '../../api'
import {
  EMPTY_HUBSPOT_FIELDS,
  HUBSPOT_FALLBACK_FIELDS,
  hubSpotFieldHint,
  hubSpotFieldOptions,
  isHubSpotPropertiesExpression,
  nextHubSpotFieldName,
  normalizeHubSpotProperties,
  parseHubSpotPropertiesInput,
  rawHubSpotProperties,
  renameHubSpotProperty,
} from '../../utils/hubspotFields'
import './HubSpotFields.css'

/**
 * Inline field builder for HubSpot create/update operations.
 *
 * Mirrors n8n's HubSpot property mapping pattern:
 * - live property discovery from `/crm/v3/properties/{objectType}` (via the
 *   connector's object-fields endpoint), including custom properties;
 * - field-by-field selection plus upstream expression mapping;
 * - a raw JSON/expression escape hatch for bulk/dynamic `properties`.
 */
export default function HubSpotFields({
  value,
  onChange,
  objectName = '',
  credentialId = '',
  mapping = [],
  onPreview,
  required = false,
  error = null,
}) {
  const [fields, setFields] = useState([])
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState(null)
  const [reloadToken, setReloadToken] = useState(0)
  const [collapsed, setCollapsed] = useState({})
  const [renameError, setRenameError] = useState('')

  const isExpression = isHubSpotPropertiesExpression(value)
  const record = normalizeHubSpotProperties(value)
  const fieldNames = Object.keys(record)
  const fallbackFields = HUBSPOT_FALLBACK_FIELDS[objectName] || EMPTY_HUBSPOT_FIELDS
  const effectiveFields = fields.length > 0 ? fields : fallbackFields
  const usingFallback = fields.length === 0 && fallbackFields.length > 0

  const fieldMetaMap = useMemo(() => {
    const map = new Map()
    for (const field of effectiveFields) {
      if (field?.name) map.set(String(field.name), field)
    }
    return map
  }, [effectiveFields])

  const options = useMemo(
    () => hubSpotFieldOptions(effectiveFields),
    [effectiveFields],
  )

  useEffect(() => {
    if (!objectName) {
      setFields([])
      setLoadError(null)
      setLoading(false)
      return undefined
    }
    let active = true
    setLoading(true)
    setLoadError(null)
    api
      .connectorObjectFields('hubspot', objectName, credentialId || '')
      .then((result) => {
        if (!active) return
        const list = Array.isArray(result?.fields)
          ? result.fields
          : Array.isArray(result?.data?.fields)
            ? result.data.fields
            : []
        setFields(list)
      })
      .catch((err) => {
        if (!active) return
        setFields([])
        setLoadError(err?.message || 'Could not load HubSpot fields.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [objectName, credentialId, reloadToken])

  const toggleField = (name) => {
    setCollapsed((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const toggleAll = (collapse) => {
    if (!collapse) {
      setCollapsed({})
      return
    }
    const next = {}
    for (const name of fieldNames) next[name] = true
    setCollapsed(next)
  }

  const addField = () => {
    const name = nextHubSpotFieldName(record, effectiveFields)
    onChange({ ...record, [name]: '' })
    setRenameError('')
    setCollapsed((prev) => {
      if (!prev[name]) return prev
      const next = { ...prev }
      delete next[name]
      return next
    })
  }

  const removeField = (name) => {
    const next = { ...record }
    delete next[name]
    onChange(next)
    setRenameError('')
    setCollapsed((prev) => {
      if (!(name in prev)) return prev
      const copy = { ...prev }
      delete copy[name]
      return copy
    })
  }

  const setFieldValue = (name, nextValue) => {
    onChange({ ...record, [name]: nextValue ?? '' })
  }

  const renameField = (oldName, newName) => {
    const target = String(newName ?? '').trim()
    if (!target || target === oldName) return
    const result = renameHubSpotProperty(record, oldName, target)
    if (!result.ok) {
      setRenameError(result.error)
      return
    }
    setRenameError('')
    onChange(result.record)
    setCollapsed((prev) => {
      if (!(oldName in prev)) return prev
      const copy = { ...prev }
      const wasCollapsed = copy[oldName]
      delete copy[oldName]
      if (wasCollapsed) copy[target] = true
      return copy
    })
  }

  const convertExpressionToFields = () => {
    let next = {}
    const text = typeof value === 'string' ? value.trim() : ''
    if (text) {
      try {
        const parsed = JSON.parse(text)
        if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) next = parsed
      } catch {
        // An expression cannot be split into fields; switching modes clears it.
      }
    }
    onChange(next)
    setRenameError('')
  }

  const rawText = rawHubSpotProperties(value)
  const allCollapsed = fieldNames.length > 0 && fieldNames.every((name) => Boolean(collapsed[name]))

  return (
    <div className="hs-fields" data-testid="hs-fields-editor">
      <div className="hs-fields-head">
        <div className="hs-fields-title">
          <h4>
            Fields
            {fieldNames.length > 0 && (
              <span className="hs-fields-count">({fieldNames.length})</span>
            )}
            {required && <span className="dncp-required-mark">*</span>}
          </h4>
          {objectName && <span className="hs-fields-object">{objectName}</span>}
        </div>
        <div className="hs-fields-actions">
          {fieldNames.length > 0 && !isExpression && (
            <button
              type="button"
              className="ghost small"
              onClick={() => toggleAll(!allCollapsed)}
              title={allCollapsed ? 'Expand all fields' : 'Collapse all fields'}
            >
              {allCollapsed ? 'Expand all' : 'Collapse all'}
            </button>
          )}
          {!isExpression && (
            <button
              type="button"
              className="ghost small"
              onClick={addField}
              data-testid="hs-add-field"
            >
              + Add Field
            </button>
          )}
        </div>
      </div>

      <div className="hs-fields-hint-row">
        {loading && (
          <span className="dncp-field-hint">Loading {objectName} fields…</span>
        )}
        {!loading && loadError && (
          <span
            className="dncp-field-hint hs-fields-warning"
            data-testid="hs-fields-discovery-error"
          >
            Live field discovery unavailable ({loadError}).{' '}
            {usingFallback ? 'Showing common fields; ' : ''}you can still type a
            property API name or use raw JSON.
            <button
              type="button"
              className="hs-inline-link"
              onClick={() => setReloadToken((token) => token + 1)}
            >
              Retry
            </button>
          </span>
        )}
        {!loading && !loadError && objectName && fields.length > 0 && (
          <span className="dncp-field-hint">
            {fields.length} field{fields.length === 1 ? '' : 's'} discovered for{' '}
            {objectName}. Search by label or API name.
          </span>
        )}
        {!objectName && (
          <span className="dncp-field-hint">
            Choose an object type first to load its HubSpot fields.
          </span>
        )}
      </div>

      {isExpression ? (
        <div className="hs-fields-expression" data-testid="hs-fields-expression-note">
          <p className="dncp-field-hint">
            Properties is currently a dynamic expression/JSON string. Edit it in
            Raw JSON / expression below, or replace it with field-by-field
            editing.
          </p>
          <button
            type="button"
            className="ghost small"
            onClick={convertExpressionToFields}
            data-testid="hs-replace-expression"
            title="Replace the expression with mapped fields"
          >
            Replace with fields
          </button>
        </div>
      ) : (
        <div className="hs-fields-list">
          {fieldNames.length === 0 && (
            <p className="dncp-field-hint hs-fields-empty">
              No fields mapped yet. Add a field or edit the raw properties below.
            </p>
          )}
          {fieldNames.map((fieldName, index) => {
            const meta = fieldMetaMap.get(fieldName)
            const title = meta?.label || fieldName
            const fieldType = meta?.type || ''
            const isRequired = Boolean(meta?.required)
            const isCollapsed = Boolean(collapsed[fieldName])
            const usedByOthers = new Set(
              fieldNames.filter((name) => name !== fieldName),
            )
            const fieldOptions = options.filter(
              (option) => option.value === fieldName || !usedByOthers.has(option.value),
            )
            const hint = hubSpotFieldHint(meta)
            return (
              <div
                key={fieldName}
                className={`hs-field ${isCollapsed ? 'is-collapsed' : 'is-open'}`}
                data-testid={`hs-field-${fieldName}`}
              >
                <div className="hs-field-head">
                  <button
                    type="button"
                    className="hs-field-toggle"
                    onClick={() => toggleField(fieldName)}
                    aria-expanded={!isCollapsed}
                    title={isCollapsed ? 'Expand field' : 'Collapse field'}
                  >
                    <span className={`hs-field-arrow ${!isCollapsed ? 'open' : ''}`}>
                      <svg
                        width="11"
                        height="11"
                        viewBox="0 0 24 24"
                        fill="none"
                        stroke="currentColor"
                        strokeWidth="2.5"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      >
                        <polyline points="9 18 15 12 9 6" />
                      </svg>
                    </span>
                    <span className="hs-field-index">Field {index + 1}</span>
                    <span className="hs-field-name">{fieldName}</span>
                    {meta?.label && meta.label !== fieldName && (
                      <span className="hs-field-label">{meta.label}</span>
                    )}
                  </button>
                  <span className="hs-field-badges">
                    {isRequired && (
                      <span className="hs-badge hs-badge-required">required</span>
                    )}
                    {fieldType && <span className="hs-badge">{fieldType}</span>}
                  </span>
                  <button
                    type="button"
                    className="ghost small hs-field-remove"
                    onClick={() => removeField(fieldName)}
                    aria-label={`Remove ${fieldName}`}
                    title="Remove field"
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
                {!isCollapsed && (
                  <div className="hs-field-body">
                    <label className="hs-field-control">
                      <span className="hs-field-control-label">Property</span>
                      <SearchableSelect
                        value={fieldName}
                        onChange={(next) => renameField(fieldName, next)}
                        options={fieldOptions}
                        placeholder="Select a HubSpot property…"
                        searchPlaceholder="Search by label or API name…"
                        emptyMessage="No matching properties. Type to use an API name."
                        allowCustom
                        customLabel="Use property API name"
                        clearable={false}
                        loading={loading}
                        maxDropdownHeight={260}
                      />
                    </label>
                    <div className="hs-field-control">
                      <span className="hs-field-control-label">Value</span>
                      <MappingInput
                        schema={{
                          title: '',
                          placeholder: meta?.description || `Value for ${title}`,
                          type: fieldType,
                        }}
                        value={record[fieldName] ?? ''}
                        onChange={(next) => setFieldValue(fieldName, next)}
                        path={`properties.${fieldName}`}
                        mapping={mapping}
                        onPreview={onPreview}
                        showLabel={false}
                      />
                    </div>
                    {hint && (
                      <span className="dncp-field-hint hs-field-hint">{hint}</span>
                    )}
                  </div>
                )}
              </div>
            )
          })}
        </div>
      )}

      {renameError && (
        <span className="dncp-field-error" role="alert" data-testid="hs-rename-error">
          {renameError}
        </span>
      )}
      {error && (
        <span
          className="dncp-field-error"
          role="alert"
          data-testid="dncp-error-properties"
        >
          {error}
        </span>
      )}

      <details className="hs-fields-raw" open={isExpression || undefined}>
        <summary>Raw JSON / expression</summary>
        <textarea
          id="dncp-input-properties"
          className="dncp-input dncp-textarea"
          aria-invalid={error ? 'true' : undefined}
          value={rawText}
          onChange={(event) => onChange(parseHubSpotPropertiesInput(event.target.value))}
          rows={3}
          placeholder='{"email": "{{ $json.email }}"}'
        />
        <span className="dncp-field-hint">
          Advanced: edit properties as JSON or a dynamic expression.
        </span>
      </details>
    </div>
  )
}
