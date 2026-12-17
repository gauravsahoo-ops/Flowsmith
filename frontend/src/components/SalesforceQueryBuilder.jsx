import { useEffect, useMemo, useRef, useState } from 'react'
import MappingInput from './MappingField'
import { api } from '../api'
import './SalesforceQueryBuilder.css'

export const SALESFORCE_QUERY_OPERATORS = [
  { value: '=', label: 'Equals (=)' },
  { value: '!=', label: 'Not equal (!=)' },
  { value: '>', label: 'Greater than (>)' },
  { value: '>=', label: 'Greater or equal (>=)' },
  { value: '<', label: 'Less than (<)' },
  { value: '<=', label: 'Less or equal (<=)' },
  { value: 'LIKE', label: 'Like (pattern)' },
  { value: 'NOT LIKE', label: 'Not like' },
  { value: 'CONTAINS', label: 'Contains text' },
  { value: 'IN', label: 'In list' },
  { value: 'NOT IN', label: 'Not in list' },
]

export function defaultSalesforceQueryFields(objectName) {
  const obj = String(objectName || '').toLowerCase()
  if (obj === 'task') return 'Id, Subject, Status, Priority, LastModifiedDate'
  if (obj === 'case') return 'Id, CaseNumber, Subject, Status, LastModifiedDate'
  if (obj === 'user') return 'Id, Name, Email, IsActive'
  if (obj === 'opportunity') return 'Id, Name, StageName, Amount, LastModifiedDate'
  return 'Id, Name, LastModifiedDate'
}

function escapeSoqlString(value) {
  return String(value).replace(/\\/g, '\\\\').replace(/'/g, "\\'")
}

function renderConditionValue(operator, value) {
  const op = String(operator || '=').trim().toUpperCase()
  if (op === 'IN' || op === 'NOT IN') {
    const values = Array.isArray(value)
      ? value
      : String(value ?? '')
          .split(',')
          .map((part) => part.trim())
          .filter(Boolean)
    if (!values.length) return null
    return `(${values.map((item) => `'${escapeSoqlString(item)}'`).join(', ')})`
  }
  if (op === 'CONTAINS') {
    if (value === undefined || value === null || String(value).trim() === '') return null
    return `'%${escapeSoqlString(value)}%'`
  }
  if (value === undefined || value === null || String(value).trim() === '') return null
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'number' && Number.isFinite(value)) return String(value)
  return `'${escapeSoqlString(value)}'`
}

export function buildSalesforceSoql(params = {}, objectName = '') {
  const obj = String(objectName || params.object_name || 'Account').trim() || 'Account'
  const rawFields = String(params.fields || '').trim()
  const fields = rawFields
    ? rawFields
        .split(',')
        .map((part) => part.trim())
        .filter(Boolean)
        .join(', ')
    : defaultSalesforceQueryFields(obj)
  let soql = `SELECT ${fields} FROM ${obj}`

  const conditions = Array.isArray(params.conditions) ? params.conditions : []
  const clauses = []
  for (const condition of conditions) {
    if (!condition || typeof condition !== 'object') continue
    const field = String(condition.field || '').trim()
    if (!field) continue
    const operator = String(condition.operator || '=').trim().toUpperCase()
    const rendered = renderConditionValue(operator, condition.value)
    if (rendered === null) continue
    if (operator === 'CONTAINS') {
      clauses.push(`${field} LIKE ${rendered}`)
    } else if (operator === 'IN' || operator === 'NOT IN') {
      clauses.push(`${field} ${operator} ${rendered}`)
    } else {
      clauses.push(`${field} ${operator} ${rendered}`)
    }
  }
  if (clauses.length) {
    const logic = String(params.filter_logic || 'AND').trim().toUpperCase() === 'OR' ? 'OR' : 'AND'
    soql += ` WHERE ${clauses.join(` ${logic} `)}`
  }
  const orderBy = String(params.order_by || '').trim()
  if (orderBy) soql += ` ORDER BY ${orderBy}`
  const limit = Number(params.limit || 0)
  if (Number.isFinite(limit) && limit > 0) soql += ` LIMIT ${Math.floor(limit)}`
  return soql
}

/**
 * Visual condition builder for Salesforce Get Many / SOQL Query.
 *
 * Produces SOQL from fields + field/operator/value rows, while keeping the
 * generated query in params.soql so previews and legacy tools stay in sync.
 */
export default function SalesforceQueryBuilder({
  params = {},
  objectName = '',
  onParamsChange,
  mapping = [],
  onPreview = null,
}) {
  const paramsRef = useRef(params)
  paramsRef.current = params
  const [fieldMeta, setFieldMeta] = useState([])
  const targetObject = String(objectName || params.object_name || 'Account').trim() || 'Account'
  const conditions = Array.isArray(params.conditions) ? params.conditions : []

  useEffect(() => {
    if (!targetObject) {
      setFieldMeta([])
      return undefined
    }
    let alive = true
    api
      .salesforceObjectSchema(targetObject)
      .then((data) => {
        if (alive) setFieldMeta(Array.isArray(data?.fields) ? data.fields : [])
      })
      .catch(() => {
        if (alive) setFieldMeta([])
      })
    return () => {
      alive = false
    }
  }, [targetObject])

  const preview = useMemo(
    () => buildSalesforceSoql({ ...params, object_name: targetObject }, targetObject),
    [params, targetObject],
  )

  const latestPreviewRef = useRef(preview)
  latestPreviewRef.current = preview

  const commit = (patch) => {
    const next = {
      ...paramsRef.current,
      ...patch,
      query_mode: 'conditions',
      object_name: targetObject,
    }
    next.soql = buildSalesforceSoql(next, targetObject)
    onParamsChange(next)
  }

  // Keep generated SOQL synced when switching mode or changing object fields.
  useEffect(() => {
    const current = String(paramsRef.current.soql || '')
    if (preview && preview !== current) {
      onParamsChange({
        ...paramsRef.current,
        query_mode: 'conditions',
        object_name: targetObject,
        soql: preview,
      })
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [preview, targetObject])

  const addCondition = () => {
    commit({
      conditions: [...conditions, { field: '', operator: '=', value: '' }],
    })
  }

  const updateCondition = (index, patch) => {
    commit({
      conditions: conditions.map((condition, i) =>
        i === index ? { ...condition, ...patch } : condition,
      ),
    })
  }

  const removeCondition = (index) => {
    commit({ conditions: conditions.filter((_, i) => i !== index) })
  }

  const fieldListId = `sf-query-fields-${targetObject.replace(/[^A-Za-z0-9_-]/g, '_')}`

  return (
    <div className="sf-query-builder" data-testid="sf-query-builder">
      <div className="sf-qb-row">
        <label className="sf-qb-field">
          <span>Fields to select</span>
          <input
            type="text"
            className="dncp-input"
            value={params.fields ?? ''}
            placeholder={defaultSalesforceQueryFields(targetObject)}
            onChange={(event) => commit({ fields: event.target.value })}
            aria-label="Fields to select"
          />
        </label>
        <label className="sf-qb-field" style={{ flex: '0 1 170px' }}>
          <span>Combine conditions</span>
          <select
            className="dncp-input"
            value={String(params.filter_logic || 'AND').toUpperCase() === 'OR' ? 'OR' : 'AND'}
            onChange={(event) => commit({ filter_logic: event.target.value })}
            aria-label="Combine conditions"
          >
            <option value="AND">ALL match (AND)</option>
            <option value="OR">ANY match (OR)</option>
          </select>
        </label>
      </div>

      <span className="dncp-field-hint">
        Leave Fields empty to use the default field list ({defaultSalesforceQueryFields(targetObject)}).
      </span>

      <div className="sf-qb-conditions">
        {conditions.length === 0 && (
          <p className="dncp-field-hint">No conditions yet. All {targetObject} records are returned.</p>
        )}
        <datalist id={fieldListId}>
          {fieldMeta.map((field) => (
            <option key={field.name} value={field.name}>
              {field.label || field.name}
            </option>
          ))}
        </datalist>
        {conditions.map((condition, index) => {
          const operator = String(condition.operator || '=').toUpperCase()
          const showValue = true
          return (
            <div className="sf-qb-condition" key={index} data-testid={`sf-condition-${index}`}>
              <label className="sf-qb-field">
                <span>Field</span>
                <input
                  type="text"
                  className="dncp-input"
                  list={fieldListId}
                  value={condition.field ?? ''}
                  onChange={(event) => updateCondition(index, { field: event.target.value })}
                  placeholder="Name, Email, Industry..."
                  aria-label={`Condition ${index + 1} field`}
                />
              </label>
              <label className="sf-qb-field" style={{ flex: '0 1 155px' }}>
                <span>Operator</span>
                <select
                  className="dncp-input"
                  value={operator}
                  onChange={(event) => updateCondition(index, { operator: event.target.value })}
                  aria-label={`Condition ${index + 1} operator`}
                >
                  {SALESFORCE_QUERY_OPERATORS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              </label>
              {showValue && (
                <div className="sf-qb-field">
                  <span>{operator === 'IN' || operator === 'NOT IN' ? 'Values (comma-separated)' : 'Value'}</span>
                  <MappingInput
                    schema={{
                      title: '',
                      placeholder: operator === 'IN' || operator === 'NOT IN'
                        ? 'A, B, C'
                        : 'Static value or {{ $json.field }}',
                    }}
                    value={condition.value ?? ''}
                    onChange={(next) => updateCondition(index, { value: next ?? '' })}
                    path={`conditions.${index}.value`}
                    mapping={mapping}
                    onPreview={onPreview}
                    showLabel={false}
                  />
                </div>
              )}
              <button
                type="button"
                className="sf-qb-remove"
                onClick={() => removeCondition(index)}
                aria-label={`Remove condition ${index + 1}`}
                title="Remove condition"
              >
                <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                  <line x1="18" y1="6" x2="6" y2="18" />
                  <line x1="6" y1="6" x2="18" y2="18" />
                </svg>
              </button>
            </div>
          )
        })}
        <button
          type="button"
          className="ghost small"
          onClick={addCondition}
          data-testid="sf-add-condition"
          style={{ alignSelf: 'flex-start' }}
        >
          + Add Condition
        </button>
      </div>

      <div className="sf-qb-row">
        <label className="sf-qb-field">
          <span>Order by (optional)</span>
          <input
            type="text"
            className="dncp-input"
            value={params.order_by ?? ''}
            onChange={(event) => commit({ order_by: event.target.value })}
            placeholder="Name ASC"
            aria-label="Order by"
          />
        </label>
        <label className="sf-qb-field" style={{ flex: '0 1 120px' }}>
          <span>Limit (0 = none)</span>
          <input
            type="number"
            min={0}
            className="dncp-input"
            value={params.limit ?? 0}
            onChange={(event) => commit({ limit: Number(event.target.value) || 0 })}
            aria-label="Limit"
          />
        </label>
      </div>

      <div className="sf-qb-preview">
        <span className="sf-qb-preview-label">Generated SOQL</span>
        <pre data-testid="sf-query-preview">{preview}</pre>
      </div>
    </div>
  )
}
