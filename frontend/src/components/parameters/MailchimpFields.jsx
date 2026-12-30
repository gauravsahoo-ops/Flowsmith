import { useEffect, useMemo, useState } from 'react'
import SearchableSelect from '../SearchableSelect'
import MailchimpFieldValueInput from './MailchimpFieldValueInput'
import { api } from '../../api'
import {
  MAILCHIMP_FALLBACK_FIELDS,
  isMailchimpFieldsExpression,
  mailchimpFieldHint,
  mailchimpFieldOptions,
  nextMailchimpFieldName,
  normalizeMailchimpFields,
  parseMailchimpFieldsInput,
  rawMailchimpFields,
  renameMailchimpField,
} from '../../utils/mailchimpFields'
import './MailchimpFields.css'

/**
 * Inline Fields editor for Mailchimp add/update contact operations.
 *
 * Mirrors the Salesforce/HubSpot custom-fields card:
 * - live discovery of every merge field (standard + custom) configured on the
 *   selected audience via `/lists/{list_id}/merge-fields`;
 * - expandable field rows with a searchable field picker and expression-aware
 *   value input;
 * - a raw JSON / expression escape hatch that preserves existing workflow
 *   expressions such as `{{ $json.merge_fields }}`.
 */
export default function MailchimpFields({
  value,
  onChange,
  listId = '',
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
  const [expanded, setExpanded] = useState({})
  const [renameError, setRenameError] = useState('')

  const isExpression = isMailchimpFieldsExpression(value)
  const record = normalizeMailchimpFields(value)
  const fieldNames = Object.keys(record)
  const usingFallback = fields.length === 0
  const effectiveFields = usingFallback ? MAILCHIMP_FALLBACK_FIELDS : fields

  const fieldMetaMap = useMemo(() => {
    const map = new Map()
    const caseInsensitive = new Map()
    for (const field of effectiveFields) {
      if (!field?.name) continue
      const name = String(field.name)
      map.set(name, field)
      caseInsensitive.set(name.toUpperCase(), field)
    }
    return { exact: map, caseInsensitive }
  }, [effectiveFields])

  const fieldOptions = useMemo(
    () => mailchimpFieldOptions(effectiveFields),
    [effectiveFields],
  )

  useEffect(() => {
    const audienceId = String(listId || '').trim()
    if (!audienceId) {
      setFields([])
      setLoadError(null)
      setLoading(false)
      return undefined
    }
    let active = true
    setFields([])
    setLoading(true)
    setLoadError(null)
    api
      .connectorObjectFields('mailchimp', audienceId, credentialId || '')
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
        setLoadError(err?.message || 'Could not load Mailchimp merge fields.')
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [listId, credentialId, reloadToken])

  const toggleField = (name) => {
    setExpanded((prev) => ({ ...prev, [name]: !prev[name] }))
  }

  const toggleAll = (expandAllFields) => {
    if (!expandAllFields) {
      setExpanded({})
      return
    }
    const next = {}
    for (const name of fieldNames) next[name] = true
    setExpanded(next)
  }

  const addField = () => {
    const name = nextMailchimpFieldName(record, effectiveFields)
    onChange({ ...record, [name]: '' })
    setRenameError('')
    setExpanded((prev) => ({ ...prev, [name]: true }))
  }

  const removeField = (name) => {
    const next = { ...record }
    delete next[name]
    onChange(next)
    setRenameError('')
    setExpanded((prev) => {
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
    const result = renameMailchimpField(record, oldName, target)
    if (!result.ok) {
      setRenameError(result.error)
      return
    }
    setRenameError('')
    onChange(result.record)
    setExpanded((prev) => {
      if (!(oldName in prev)) return prev
      const copy = { ...prev }
      const wasExpanded = copy[oldName]
      delete copy[oldName]
      if (wasExpanded) copy[target] = true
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

  const rawText = rawMailchimpFields(value)
  const allCollapsed = fieldNames.length > 0 && fieldNames.every((name) => !expanded[name])
  const currentMeta = (name) => (
    fieldMetaMap.exact.get(name)
    || fieldMetaMap.caseInsensitive.get(String(name).toUpperCase())
  )

  return (
    <div className="mc-fields" data-testid="mc-fields-editor">
      <div className="mc-fields-head">
        <h4>
          Fields
          {fieldNames.length > 0 && (
            <span className="mc-fields-count">({fieldNames.length})</span>
          )}
          {required && <span className="dncp-required-mark">*</span>}
        </h4>
        <div className="mc-fields-line" />
        {fieldNames.length > 0 && !isExpression && (
          <div className="mc-fields-actions">
            <button
              type="button"
              className="ghost small"
              onClick={() => toggleAll(allCollapsed)}
              title={allCollapsed ? 'Expand all fields' : 'Collapse all fields'}
            >
              {allCollapsed ? 'Expand all' : 'Collapse all'}
            </button>
          </div>
        )}
      </div>

      <div className="mc-fields-hint-row">
        {loading && (
          <span className="dncp-field-hint">Loading merge fields for audience…</span>
        )}
        {!loading && loadError && (
          <span
            className="dncp-field-hint mc-fields-warning"
            data-testid="mc-fields-discovery-error"
          >
            Live field discovery unavailable ({loadError}).{' '}
            {usingFallback ? 'Showing standard Mailchimp fields; ' : ''}you can
            still type a custom merge tag or use raw JSON.
            <button
              type="button"
              className="mc-inline-link"
              onClick={() => setReloadToken((token) => token + 1)}
            >
              Retry
            </button>
          </span>
        )}
        {!loading && !loadError && !String(listId || '').trim() && (
          <span className="dncp-field-hint">
            Choose an audience to load all Mailchimp merge fields. Standard
            fields are available below and you can type any custom merge tag.
          </span>
        )}
        {!loading && !loadError && String(listId || '').trim() && fields.length > 0 && (
          <span className="dncp-field-hint">
            {fields.length} merge field{fields.length === 1 ? '' : 's'} discovered
            for audience {listId}.
          </span>
        )}
      </div>

      {isExpression ? (
        <div className="mc-fields-expression" data-testid="mc-fields-expression-note">
          <p className="dncp-field-hint">
            Merge fields is currently a dynamic expression/JSON string. Keep it
            in Raw JSON / expression below, or replace it with field-by-field
            editing.
          </p>
          <button
            type="button"
            className="ghost small"
            onClick={convertExpressionToFields}
            data-testid="mc-replace-expression"
            title="Replace the expression with mapped fields"
          >
            Replace with fields
          </button>
        </div>
      ) : (
        <>
          <div className="mc-fields-list">
            {fieldNames.length === 0 && (
              <p className="dncp-field-hint mc-fields-empty">
                No fields mapped yet. Add a field or edit the raw JSON below.
              </p>
            )}
            {fieldNames.map((fieldName, index) => {
              const meta = currentMeta(fieldName)
              const fieldType = meta?.type || ''
              const isRequired = Boolean(meta?.required)
              const isOpen = Boolean(expanded[fieldName])
              const usedByOthers = new Set(
                fieldNames.filter((name) => name !== fieldName),
              )
              const options = fieldOptions.filter(
                (option) => option.value === fieldName || !usedByOthers.has(option.value),
              )
              if (!options.some((option) => option.value === fieldName)) {
                options.unshift({
                  value: fieldName,
                  label: meta?.label || fieldName,
                  meta: fieldName,
                })
              }
              const hint = mailchimpFieldHint(meta)
              const subtitle = meta?.label && meta.label !== fieldName
                ? `${meta.label} (${fieldName})`
                : fieldName
              return (
                <div
                  key={fieldName}
                  className={`mc-field ${isOpen ? 'is-open' : 'is-collapsed'}`}
                  data-testid={`mc-field-${fieldName}`}
                >
                  <div className="mc-field-head">
                    <button
                      type="button"
                      className="mc-field-toggle"
                      onClick={() => toggleField(fieldName)}
                      aria-expanded={isOpen}
                      title={isOpen ? 'Click to collapse' : 'Click to expand'}
                    >
                      <span className={`mc-field-arrow ${isOpen ? 'open' : ''}`}>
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
                      <span className="mc-field-title">Custom Field {index + 1}</span>
                      <span className="mc-field-meta">{subtitle}</span>
                    </button>
                    <span className="mc-field-badges">
                      {isRequired && (
                        <span className="mc-badge mc-badge-required">required</span>
                      )}
                      {fieldType && <span className="mc-badge">{fieldType}</span>}
                    </span>
                    <button
                      type="button"
                      className="ghost small mc-field-remove"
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
                  {isOpen && (
                    <div className="mc-field-body">
                      <label className="mc-field-control">
                        <span className="mc-field-control-label">Field</span>
                        <SearchableSelect
                          value={fieldName}
                          onChange={(next) => renameField(fieldName, next)}
                          options={options}
                          placeholder="Select a Mailchimp merge field…"
                          searchPlaceholder="Search by label or merge tag…"
                          emptyMessage="No matching fields. Type to use a merge tag."
                          allowCustom
                          customLabel="Use merge tag"
                          clearable={false}
                          loading={loading}
                          maxDropdownHeight={260}
                        />
                      </label>
                      <div className="mc-field-control">
                        <span className="mc-field-control-label">Value</span>
                        <MailchimpFieldValueInput
                          field={meta}
                          fieldName={fieldName}
                          value={record[fieldName] ?? ''}
                          onChange={(next) => setFieldValue(fieldName, next)}
                          mapping={mapping}
                          onPreview={onPreview}
                        />
                      </div>
                      {hint && (
                        <span className="dncp-field-hint mc-field-hint">{hint}</span>
                      )}
                    </div>
                  )}
                </div>
              )
            })}
          </div>

          <button
            type="button"
            className="ghost"
            onClick={addField}
            style={{ marginTop: 8, alignSelf: 'flex-start' }}
            data-testid="mc-add-field"
          >
            + Add Field
          </button>
        </>
      )}

      {renameError && (
        <span className="dncp-field-error" role="alert" data-testid="mc-rename-error">
          {renameError}
        </span>
      )}
      {error && (
        <span
          className="dncp-field-error"
          role="alert"
          data-testid="dncp-error-merge_fields"
        >
          {error}
        </span>
      )}

      <details className="mc-fields-raw" open={isExpression || undefined}>
        <summary>Raw JSON / expression</summary>
        <textarea
          id="dncp-input-merge_fields"
          className="dncp-input dncp-textarea"
          aria-invalid={error ? 'true' : undefined}
          value={rawText}
          onChange={(event) => onChange(parseMailchimpFieldsInput(event.target.value))}
          rows={3}
          placeholder='{"FNAME": "{{ $json.first_name }}"}'
        />
        <span className="dncp-field-hint">
          Advanced: edit merge fields as JSON or a dynamic expression.
        </span>
      </details>
    </div>
  )
}
