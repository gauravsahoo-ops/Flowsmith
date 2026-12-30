import React, { useEffect, useState, useMemo, useCallback } from 'react'
import MappingField from '../MappingField'
import RevenueFieldMapper from './RevenueFieldMapper'
import HubSpotFields from './HubSpotFields'
import MailchimpFields from './MailchimpFields'
import GoogleSheetsFields from './GoogleSheetsFields'
import GoogleSheetsFilters from './GoogleSheetsFilters'
import GoogleAnalyticsReportBuilder from './GoogleAnalyticsReportBuilder'
import HubSpotSearchFilters from './HubSpotSearchFilters'
import { GA4_BUILDER_FIELD_SET, GA4_REPORT_OPERATIONS } from '../../utils/googleAnalyticsBuilder'
import MultiValueSelect from './MultiValueSelect'
import SearchableSelect from '../SearchableSelect'
import { CollapsibleSection } from '../shared/CollapsibleSection'
import { validateField, groupFields } from './parameterValidation'
import { buildOperationSearchOptions } from '../../utils/operationOptions'
import { api } from '../../api'
import './DynamicNodeConfigPanel.css'

export function listToText(value) {
  if (!Array.isArray(value)) return value ?? ''
  return value
    .map((item) => (typeof item === 'object' && item !== null ? JSON.stringify(item) : String(item ?? '')))
    .join('\n')
}

export function parseListText(raw) {
  const text = raw.trim()
  if (!text) return []
  try {
    const parsed = JSON.parse(text)
    return Array.isArray(parsed) ? parsed : [parsed]
  } catch {
    // Fall back to one item per line, preserving object/array lines as JSON.
    return raw
      .split('\n')
      .map((line) => line.trim())
      .filter(Boolean)
      .map((line) => {
        if (line.startsWith('{') || line.startsWith('[')) {
          try {
            return JSON.parse(line)
          } catch {
            return line
          }
        }
        return line
      })
  }
}

const HUBSPOT_STANDARD_OBJECT_OPTIONS = [
  { value: 'contacts', label: 'Contacts', description: 'Standard object', category: 'Standard' },
  { value: 'companies', label: 'Companies', description: 'Standard object', category: 'Standard' },
  { value: 'deals', label: 'Deals', description: 'Standard object', category: 'Standard' },
  { value: 'tickets', label: 'Tickets', description: 'Standard object', category: 'Standard' },
  { value: 'products', label: 'Products', description: 'Standard object', category: 'Standard' },
  { value: 'quotes', label: 'Quotes', description: 'Standard object', category: 'Standard' },
]

export default function DynamicNodeConfigPanel({
  node,
  meta,
  onParamsChange,
  onSettingsChange,
  credentials = [],
  onCredentialChange,
  mapping = [],
  onPreview,
  _inputData,
  executing = false,
  onExecuteStep,
}) {
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState(node?.last_execution?.output ?? null)
  const [testError, setTestError] = useState(null)
  const [hubspotObjects, setHubspotObjects] = useState([])
  const [hubspotObjectsLoading, setHubspotObjectsLoading] = useState(false)
  const [hubspotObjectsError, setHubspotObjectsError] = useState(null)
  const [dynamicOptions, setDynamicOptions] = useState({})
  const [fieldMapperOpen, setFieldMapperOpen] = useState(false)

  const params = useMemo(() => node?.parameters || {}, [node?.parameters])
  const settings = useMemo(() => node?.settings || {}, [node?.settings])

  const isHubspot = node?.type === 'hubspot'
  const isGoogleSheets = node?.type === 'google_sheets'
  const isGoogleAnalytics = node?.type === 'google_analytics'
  const isMailchimp = node?.type === 'mailchimp'
  const hubspotCredentialId = node?.credentials?.hubspot || ''

  // HubSpot custom objects are portal-specific and can be created after the
  // OAuth connection, so the object picker is discovered live instead of
  // relying on a hard-coded enum.
  useEffect(() => {
    if (!isHubspot) {
      setHubspotObjects([])
      setHubspotObjectsError(null)
      setHubspotObjectsLoading(false)
      return undefined
    }
    let active = true
    setHubspotObjectsLoading(true)
    setHubspotObjectsError(null)
    api
      .hubspotObjects(hubspotCredentialId || null)
      .then((res) => {
        if (!active) return
        const list = Array.isArray(res?.objects) ? res.objects : Array.isArray(res?.data?.objects) ? res.data.objects : []
        setHubspotObjects(list)
      })
      .catch((err) => {
        if (!active) return
        setHubspotObjects([])
        setHubspotObjectsError(err?.message || 'Live object discovery is unavailable.')
      })
      .finally(() => {
        if (active) setHubspotObjectsLoading(false)
      })
    return () => {
      active = false
    }
  }, [isHubspot, hubspotCredentialId])

  const hubspotObjectOptions = useMemo(
    () =>
      hubspotObjects.map((obj) => ({
        value: obj.key,
        label: obj.label || obj.key,
        description: obj.is_custom ? 'Custom object' : 'Standard object',
        category: obj.is_custom ? 'Custom' : 'Standard',
        meta: obj.object_type_id || '',
        aliases: [
          obj.key,
          obj.object_type_id || '',
          obj.fully_qualified_name || '',
          'HubSpot object',
          obj.is_custom ? 'custom object' : 'standard object',
        ].filter(Boolean),
      })),
    [hubspotObjects],
  )

  // Required credential types — all of them are rendered, not just the first.
  const credentialTypes = useMemo(() => {
    return meta?.credential_types || node?.credential_types || []
  }, [meta, node])

  const connectedCount = useMemo(
    () => credentialTypes.filter((t) => Boolean(node?.credentials?.[t])).length,
    [credentialTypes, node],
  )

  // Matching credentials available in workspace for a given type
  const credentialsForType = useCallback(
    (credType) => {
      const wanted = (credType || '').toLowerCase()
      if (!wanted) return []
      return credentials.filter((c) => {
        const cType = (c.type || c.type_key || '').trim().toLowerCase()
        return cType === wanted
      })
    },
    [credentials],
  )

  // Operations metadata. The panel gates on whichever property the node
  // declares as its selector — usually `operation`, but a node like
  // rename_keys gates on `mode` instead.
  const operationsMeta = useMemo(() => meta?.operations || {}, [meta?.operations])
  const selectorName = meta?.operation_selector || 'operation'
  const operationKeys = useMemo(() => {
    if (Object.keys(operationsMeta).length > 0) {
      return Object.keys(operationsMeta)
    }
    const opProp = meta?.parameters_schema?.properties?.[selectorName]
    if (opProp?.enum) return opProp.enum
    return []
  }, [operationsMeta, meta, selectorName])

  const currentOp = params[selectorName] || operationKeys[0] || ''
  const currentOpMeta = useMemo(() => operationsMeta[currentOp] || {}, [operationsMeta, currentOp])
  // Label for the selector control — "Operation" normally, "Mode" for a node
  // that gates on a differently-named property.
  const selectorLabel = useMemo(() => {
    const fromSchema = meta?.parameters_schema?.properties?.[selectorName]?.title
    if (fromSchema) return fromSchema
    return selectorName === 'operation'
      ? 'Operation'
      : selectorName.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase())
  }, [meta, selectorName])

  // Searchable operation/method list. Aliases include the connector name and
  // the words "method"/"methods" so queries like "HubSpot methods" match
  // even though the option labels are just the operation display names.
  const operationOptions = useMemo(
    () => buildOperationSearchOptions(
      operationKeys,
      operationsMeta,
      meta?.display_name || node?.type || 'Connector',
    ),
    [operationKeys, operationsMeta, meta?.display_name, node?.type],
  )

  const handleParamChange = useCallback(
    (key, val) => {
      onParamsChange({
        ...params,
        [key]: val,
      })
    },
    [params, onParamsChange],
  )

  const handleOperationChange = useCallback(
    (newOp) => {
      onParamsChange({
        ...params,
        [selectorName]: newOp,
      })
    },
    [params, onParamsChange, selectorName],
  )

  // Settings must flow through the parent handler so the canvas re-renders;
  // mutating node.settings in place would silently drop the change.
  const handleSettingChange = useCallback(
    (key, val) => {
      if (onSettingsChange) {
        onSettingsChange(key, val)
        return
      }
      node.settings = { ...(node.settings || {}), [key]: val }
    },
    [onSettingsChange, node],
  )

  // ------------------------------------------------------------------ #
  // Field model: prefer the enriched `fields[]` produced by the backend
  // ParameterSchemaBuilder; fall back to deriving plain fields from the raw
  // JSON Schema so older endpoints still render a usable form.
  // ------------------------------------------------------------------ //
  const fields = useMemo(() => {
    if (Array.isArray(meta?.fields) && meta.fields.length > 0) return meta.fields

    const props = meta?.parameters_schema?.properties || {}
    const requiredList = meta?.parameters_schema?.required || []
    const opKeys = Object.keys(operationsMeta)

    // Mirror the backend builder: a field consumed by only some operations is
    // conditionally visible for those operations.
    const operationsFor = (name) => {
      if (name === selectorName || opKeys.length === 0) return null
      const owning = opKeys.filter((k) => (operationsMeta[k]?.properties || []).includes(name))
      if (owning.length === 0 || owning.length === opKeys.length) return null
      return owning
    }

    return Object.entries(props).map(([name, def]) => {
      const owning = operationsFor(name)
      const isAdvanced = [
        'timeout_seconds',
        'retry_max_attempts',
        'retry_backoff_seconds',
        'continue_on_error',
      ].includes(name)
      return {
        name,
        title: def.title || name.replace(/_/g, ' ').replace(/\b\w/g, (c) => c.toUpperCase()),
        type: Array.isArray(def.enum) && def.enum.length > 0 ? 'select' : def.type || 'string',
        default: def.default,
        description: def.description || '',
        placeholder: def.placeholder || '',
        required: requiredList.includes(name),
        enum: def.enum,
        options: Array.isArray(def.enum)
          ? def.enum.map((v) => ({
              label: String(v)
                .replace(/_/g, ' ')
                .replace(/\b\w/g, (c) => c.toUpperCase()),
              value: v,
            }))
          : null,
        show_if: owning ? { [selectorName]: owning } : null,
        group: isAdvanced ? 'advanced' : 'parameters',
        advanced: isAdvanced,
        minimum: def.minimum,
        maximum: def.maximum,
        min_length: def.minLength,
        max_length: def.maxLength,
        pattern: def.pattern,
        min_items: def.minItems,
        format: def.format,
      }
    })
  }, [meta?.fields, meta?.parameters_schema, operationsMeta, selectorName])

  // Provider-backed dropdowns: the backend declares `options_source` on a
  // field, and this effect loads values from the connector after a credential
  // is selected. Dependencies (for example object -> field) are sent along.
  const sourcedFields = useMemo(
    () => fields.filter((f) => f.options_source),
    [fields],
  )
  const fieldDefaults = useMemo(() => {
    const map = {}
    for (const field of fields) {
      if (field?.name && field.default !== undefined) map[field.name] = field.default
    }
    return map
  }, [fields])
  const effectiveParam = (name) => (
    params?.[name] !== undefined ? params[name] : fieldDefaults[name]
  )
  const dynamicDependencySignature = useMemo(
    () => JSON.stringify(sourcedFields.map((f) => [
      f.name,
      (f.options_source?.depends_on || []).map((dep) => [
        dep,
        params?.[dep] !== undefined ? params[dep] : fieldDefaults[dep] ?? '',
      ]),
    ])),
    [sourcedFields, params, fieldDefaults],
  )
  const credentialId = useMemo(() => {
    const map = node?.credentials || {}
    return map[node?.type] || map[meta?.type] || Object.values(map)[0] || ''
  }, [node?.credentials, node?.type, meta?.type])

  const crmObjectField = {
    hubspot: 'object_type',
    salesforce: 'object_name',
    dynamics_crm: 'entity',
    postgres: 'table',
    mysql: 'table',
    mssql: 'table',
  }[node?.type]
  const crmObjectName = crmObjectField ? params?.[crmObjectField] : ''
  const fieldMapTarget = {
    hubspot: 'properties',
    salesforce: 'record',
    dynamics_crm: 'data',
    postgres: 'rows',
    mysql: 'rows',
    mssql: 'data',
  }[node?.type]
  const fieldMapIsRows = fieldMapTarget === 'rows'
  const supportsFieldMapper = Boolean(
    !isHubspot && crmObjectField && crmObjectName && fieldMapTarget
    && ['create', 'update', 'upsert', 'insert'].includes(currentOp),
  )

  useEffect(() => {
    if (!node?.type || sourcedFields.length === 0) {
      setDynamicOptions({})
      return undefined
    }
    let active = true
    const load = async () => {
      const next = {}
      await Promise.all(sourcedFields.map(async (field) => {
        const dependsOn = field.options_source?.depends_on || []
        const depends = {}
        for (const dep of dependsOn) depends[dep] = effectiveParam(dep)
        const missingDependency = dependsOn.some((dep) => {
          const value = effectiveParam(dep)
          return value === undefined || value === ''
        })
        if (missingDependency) {
          next[field.name] = { options: [], loading: false, error: null }
          return
        }
        next[field.name] = { options: [], loading: true, error: null }
        try {
          const result = await api.connectorFieldOptions(node.type, field.name, credentialId, depends)
          next[field.name] = {
            options: Array.isArray(result?.options) ? result.options : [],
            loading: false,
            error: null,
          }
        } catch (err) {
          next[field.name] = {
            options: [],
            loading: false,
            error: err?.message || 'Could not load options from the provider.',
          }
        }
      }))
      if (active) setDynamicOptions(next)
    }
    const timer = setTimeout(load, 250)
    return () => { active = false; clearTimeout(timer) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [node?.type, credentialId, sourcedFields, dynamicDependencySignature])
  const optionsForField = useCallback((field) => {
    const dynamic = dynamicOptions[field.name]
    if (dynamic?.options?.length) return dynamic.options
    return field.options || (field.enum || []).map((v) => ({ label: String(v), value: v }))
  }, [dynamicOptions])

  // Visibility state: the selected operation plus current parameter values.
  const visibilityState = useMemo(
    () => ({ ...params, [selectorName]: currentOp }),
    [params, currentOp, selectorName],
  )

  const { main: mainFields, advanced: advancedFields } = useMemo(() => {
    // The selector (`operation`, or `mode` on rename_keys) is rendered by the
    // dedicated operation bar, not as a form field.
    const formFields = fields.filter((f) => f.name !== selectorName)
    return groupFields(formFields, visibilityState)
  }, [fields, visibilityState, selectorName])
  const showGoogleAnalyticsBuilder = Boolean(
    isGoogleAnalytics && GA4_REPORT_OPERATIONS.includes(currentOp),
  )

  // ---- validation: computed for visible fields, reported inline ----
  const fieldErrors = useMemo(() => {
    const errors = {}
    const requiredNow = new Set(currentOpMeta.required || [])
    for (const field of [...mainFields, ...advancedFields]) {
      const requiredField = requiredNow.has(field.name)
        ? { ...field, required: true }
        : field
      const message = validateField(requiredField, params[field.name])
      if (message) errors[field.name] = message
    }
    return errors
  }, [mainFields, advancedFields, params, currentOpMeta])

  const errorCount = Object.keys(fieldErrors).length

  // ---- expected output for the selected operation ----
  const outputPreview = useMemo(
    () => currentOpMeta.output_preview || currentOpMeta.output_schema || null,
    [currentOpMeta],
  )

  const handleTestStep = async () => {
    if (testing || executing) return
    if (!onExecuteStep) {
      // Never fabricate a result. A preview without an execution path would be
      // a fake success signal, so the action is simply unavailable here.
      setTestResult(null)
      setTestError(
        'Preview is unavailable for this node: no step-execution endpoint is connected. Run the workflow or use Execute Step from the canvas to obtain real output.',
      )
      return
    }
    setTesting(true)
    setTestError(null)
    setTestResult(null)
    try {
      const res = await onExecuteStep()
      setTestResult(res)
    } catch (err) {
      setTestError(err.message || 'Step execution preview failed')
    } finally {
      setTesting(false)
    }
  }

  return (
    <div className="dncp-container" data-testid="dynamic-node-config-panel">
      {/* 1. CREDENTIALS SELECTION — one picker per declared credential type */}
      {credentialTypes.length > 0 && (
        <div className="dncp-credential-section" data-testid="dncp-credential-section">
          <div className="dncp-credential-header">
            <div className="dncp-credential-title">
              <span>Authentication</span>
              <span
                className={`dncp-status-badge ${connectedCount === credentialTypes.length ? 'dncp-status-connected' : 'dncp-status-missing'}`}
              >
                <span className="dncp-status-dot" />
                {connectedCount === credentialTypes.length
                  ? 'Connected'
                  : connectedCount > 0
                    ? `${connectedCount}/${credentialTypes.length} set`
                    : 'Missing'}
              </span>
            </div>
            <span style={{ fontSize: '11px', color: 'var(--text-dim, #94a3b8)' }}>
              {credentialTypes.join(', ')}
            </span>
          </div>

          {credentialTypes.map((credType) => {
            const activeId = node?.credentials?.[credType] || ''
            const available = credentialsForType(credType)
            return (
              <div className="dncp-credential-picker" key={credType}>
                <label className="dncp-field-label" htmlFor={`dncp-cred-${credType}`}>
                  Credential
                </label>
                <select
                  id={`dncp-cred-${credType}`}
                  className="dncp-credential-select"
                  value={activeId}
                  aria-label={`${credType} credential`}
                  onChange={(e) => {
                    if (onCredentialChange) onCredentialChange(credType, e.target.value)
                  }}
                  data-testid={`dncp-credential-select-${credType}`}
                >
                  <option value="">-- Select {credType} credential --</option>
                  {available.map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name || `${credType} connection`}
                    </option>
                  ))}
                </select>
                {available.length === 0 && (
                  <span className="dncp-field-hint">
                    No {credType} credential exists in this workspace yet — create one from the
                    Credentials page.
                  </span>
                )}
              </div>
            )
          })}
        </div>
      )}

      {/* 2. RESOURCE & OPERATION BAR */}
      {operationKeys.length > 0 && (
        <div className="dncp-op-section" data-testid="dncp-operation-section">
          <div className="dncp-op-field-row">
            <label className="dncp-op-label" htmlFor="dncp-op-select">{selectorLabel}</label>
            <div data-testid="dncp-operation-select" className="dncp-op-select-wrap">
              <SearchableSelect
                value={currentOp}
                onChange={handleOperationChange}
                options={operationOptions}
                placeholder={`Select ${selectorLabel.toLowerCase()}…`}
                searchPlaceholder={`Search ${selectorLabel.toLowerCase()} or method…`}
                emptyMessage={`No ${selectorLabel.toLowerCase()} matches`}
                clearable={false}
                maxDropdownHeight={280}
              />
            </div>
          </div>

          <div className="dncp-op-meta-row">
            <span className="dncp-op-desc">
              {currentOpMeta.description || `Execute ${currentOp.replace(/_/g, ' ')} on ${meta?.display_name || 'target'}.`}
            </span>
            <div className="dncp-badges-row">
              {currentOpMeta.idempotency === 'idempotent' && (
                <span className="dncp-badge dncp-badge-idempotent">Idempotent</span>
              )}
              {currentOpMeta.idempotency === 'conditionally_idempotent' && (
                <span className="dncp-badge dncp-badge-conditional">Conditional</span>
              )}
              {currentOpMeta.idempotency === 'non_idempotent' && (
                <span className="dncp-badge dncp-badge-non-idempotent">Non-Idempotent</span>
              )}
              {currentOpMeta.retryable && (
                <span className="dncp-badge dncp-badge-retry">Auto-Retry</span>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 3. DYNAMIC PARAMETERS FORM */}
      <div className="dncp-params-form" data-testid="dncp-params-form">
        {supportsFieldMapper && (
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 10px', marginBottom: 10, border: '1px solid var(--border)', borderRadius: 8, background: 'rgba(52,211,153,0.04)' }}>
            <div style={{ flex: 1, minWidth: 0 }}>
              <strong style={{ fontSize: 12 }}>Revenue field mapper</strong>
              <div className="dncp-field-hint">Map upstream values to {crmObjectName} fields with type and required-field guidance.</div>
            </div>
            <button type="button" className="ghost small" onClick={() => setFieldMapperOpen(true)}>
              Map fields
            </button>
          </div>
        )}
        {showGoogleAnalyticsBuilder && (
          <GoogleAnalyticsReportBuilder
            operation={currentOp}
            params={params}
            onChange={onParamsChange}
            propertyId={params.property_id || ''}
            metricOptions={dynamicOptions.metrics?.options || []}
            dimensionOptions={dynamicOptions.dimensions?.options || []}
            metricsLoading={Boolean(dynamicOptions.metrics?.loading)}
            dimensionsLoading={Boolean(dynamicOptions.dimensions?.loading)}
            metricsError={dynamicOptions.metrics?.error || ''}
            dimensionsError={dynamicOptions.dimensions?.error || ''}
            errors={fieldErrors}
          />
        )}
        {mainFields.map((field) => {
          const propKey = field.name
          if (showGoogleAnalyticsBuilder && GA4_BUILDER_FIELD_SET.has(propKey)) {
            return null
          }
          const propDef = field
          const val = params[propKey]
          const effectiveVal = val === undefined ? field.default : val
          const isRequired = Boolean(field.required || (currentOpMeta.required || []).includes(propKey))
          const fieldType = field.type || 'string'
          const error = fieldErrors[propKey]
          const options = optionsForField(field)
          const dynamic = dynamicOptions[propKey]
          const isDynamicField = Boolean(field.options_source)
          const isHubspotObjectField = Boolean(
            isHubspot
            && ['object_type', 'from_object_type', 'to_object_type'].includes(propKey)
            // list_pipelines is intentionally limited to deals/tickets.
            && currentOp !== 'list_pipelines',
          )
          const selectOptions = isHubspotObjectField
            ? (hubspotObjectOptions.length > 0 ? hubspotObjectOptions : HUBSPOT_STANDARD_OBJECT_OPTIONS)
            : options
          const isMultiDynamicField = fieldType === 'list' && isDynamicField
          const isSelectField = !isMultiDynamicField && (
            fieldType === 'select' || isHubspotObjectField || isDynamicField
          )

          if (
            isGoogleSheets
            && propKey === 'columns'
            && ['append', 'append_or_update', 'update_row'].includes(currentOp)
          ) {
            const legacyValues = currentOp === 'append' && Array.isArray(params.values)
              ? params.values
              : []
            return (
              <div
                key={propKey}
                className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
                data-testid="dncp-field-columns"
              >
                <GoogleSheetsFields
                  value={val}
                  legacyValues={legacyValues}
                  range={params.range || ''}
                  onChange={(next) => {
                    const nextParams = { ...params, columns: next }
                    if (currentOp === 'append') delete nextParams.values
                    onParamsChange(nextParams)
                  }}
                  mapping={mapping}
                  onPreview={onPreview}
                  required={isRequired}
                  error={error}
                />
              </div>
            )
          }

          if (isGoogleSheets && propKey === 'filters' && currentOp === 'read') {
            return (
              <div
                key={propKey}
                className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
                data-testid="dncp-field-filters"
              >
                <GoogleSheetsFilters
                  value={val}
                  onChange={(next) => handleParamChange(propKey, next)}
                  mapping={mapping}
                  onPreview={onPreview}
                  error={error}
                />
              </div>
            )
          }

          if (isHubspot && propKey === 'filter_groups' && currentOp === 'search') {
            return (
              <div
                key={propKey}
                className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
                data-testid="dncp-field-filter_groups"
              >
                <HubSpotSearchFilters
                  value={val}
                  onChange={(next) => handleParamChange(propKey, next)}
                  objectName={crmObjectName}
                  credentialId={credentialId}
                  mapping={mapping}
                  onPreview={onPreview}
                  error={error}
                />
              </div>
            )
          }

          if (isHubspot && propKey === 'properties') {
            return (
              <div
                key={propKey}
                className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
                data-testid="dncp-field-properties"
              >
                <HubSpotFields
                  value={val}
                  onChange={(next) => handleParamChange(propKey, next)}
                  objectName={crmObjectName}
                  credentialId={credentialId}
                  mapping={mapping}
                  onPreview={onPreview}
                  required={isRequired}
                  error={error}
                />
              </div>
            )
          }

          if (isMailchimp && propKey === 'merge_fields') {
            return (
              <div
                key={propKey}
                className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
                data-testid="dncp-field-merge_fields"
              >
                <div className="dncp-field-label-row">
                  <label className="dncp-field-label">
                    {field.title}
                    {isRequired && <span className="dncp-required-mark">*</span>}
                  </label>
                </div>
                <MailchimpFields
                  value={effectiveVal}
                  onChange={(next) => handleParamChange(propKey, next)}
                  listId={params.list_id || ''}
                  credentialId={credentialId}
                  mapping={mapping}
                  onPreview={onPreview}
                  required={isRequired}
                  error={error}
                />
              </div>
            )
          }

          return (
            <div
              key={propKey}
              className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}
              data-testid={`dncp-field-${propKey}`}
            >
              <div className="dncp-field-label-row">
                <label className="dncp-field-label" htmlFor={`dncp-input-${propKey}`}>
                  {field.title}
                  {isRequired && <span className="dncp-required-mark">*</span>}
                </label>
              </div>

              {/* PROVIDER-BACKED MULTI/SINGLE SELECTS and HubSpot objects */}
              {isMultiDynamicField ? (
                <div data-testid={`dncp-multi-${propKey}`}>
                  <MultiValueSelect
                    values={val ?? field.default ?? []}
                    onChange={(next) => handleParamChange(propKey, next)}
                    options={options}
                    placeholder={field.options_source?.placeholder || 'Add values.'}
                    searchPlaceholder="Search provider values."
                    emptyMessage="No matches"
                    allowCustom
                    customLabel="Use custom value"
                    loading={Boolean(dynamic?.loading)}
                  />
                  {dynamic?.error && (
                    <span className="dncp-field-hint" style={{ color: '#f59e0b' }}>
                      Live options unavailable: {dynamic.error} You can still paste the value.
                    </span>
                  )}
                </div>
              ) : isSelectField ? (
                <div data-testid={`dncp-select-${propKey}`}>
                  <SearchableSelect
                    id={`dncp-input-${propKey}`}
                    ariaInvalid={Boolean(error)}
                    value={val ?? field.default ?? ''}
                    onChange={(next) => handleParamChange(propKey, next)}
                    options={selectOptions}
                    placeholder={
                      isHubspotObjectField
                        ? 'Select a HubSpot object…'
                        : field.options_source?.placeholder || 'Select…'
                    }
                    searchPlaceholder={
                      isHubspotObjectField
                        ? 'Search standard or custom objects…'
                        : 'Search provider values…'
                    }
                    clearable={isHubspotObjectField || isDynamicField}
                    allowCustom={isHubspotObjectField || (isDynamicField && field.options_source?.allow_custom !== false)}
                    customLabel={isHubspotObjectField ? 'Use object API name' : 'Use value'}
                    loading={Boolean((isHubspotObjectField && hubspotObjectsLoading) || dynamic?.loading)}
                    maxDropdownHeight={260}
                    emptyMessage={
                      isHubspotObjectField
                        ? 'No object matches. Type a custom object API name.'
                        : field.options_source?.empty_message || 'No matches'
                    }
                  />
                  {isDynamicField && dynamic?.error && (
                    <span className="dncp-field-hint" style={{ color: '#f59e0b' }}>
                      Live options unavailable: {dynamic.error}
                      {field.options_source?.allow_custom === false ? '' : ' You can still paste the value.'}
                    </span>
                  )}
                  {isHubspotObjectField && hubspotObjectsError && (
                    <span className="dncp-field-hint">
                      Live object discovery is unavailable ({hubspotObjectsError}). You can still type a standard
                      or custom object API name.
                    </span>
                  )}
                  {isHubspotObjectField && !hubspotObjectsLoading && !hubspotObjectsError && hubspotObjectOptions.length > 0 && (
                    <span className="dncp-field-hint">
                      {hubspotObjects.filter((o) => o.is_custom).length} custom object(s) discovered from HubSpot.
                    </span>
                  )}
                </div>
              ) : fieldType === 'boolean' ? (
                /* BOOLEAN SWITCH */
                <label className="dncp-toggle-row">
                  <input
                    type="checkbox"
                    className="dncp-toggle-input"
                    checked={Boolean(val ?? field.default)}
                    onChange={(e) => handleParamChange(propKey, e.target.checked)}
                  />
                  <span style={{ fontSize: '13px' }}>{field.description || 'Enable option'}</span>
                </label>
              ) : fieldType === 'number' ? (
                /* NUMBER */
                <input
                  type="number"
                  id={`dncp-input-${propKey}`}
                  className="dncp-input"
                  aria-invalid={error ? 'true' : undefined}
                  value={val ?? field.default ?? ''}
                  onChange={(e) => {
                    const n = e.target.value
                    handleParamChange(propKey, n === '' ? undefined : Number(n))
                  }}
                  placeholder={field.placeholder || undefined}
                  min={field.minimum ?? undefined}
                  max={field.maximum ?? undefined}
                  step="any"
                />
              ) : fieldType === 'json' || fieldType === 'object' ? (
                /* OBJECT / JSON */
                <textarea
                  id={`dncp-input-${propKey}`}
                  className="dncp-input dncp-textarea"
                  aria-invalid={error ? 'true' : undefined}
                  value={effectiveVal === null ? 'null' : typeof effectiveVal === 'object' && effectiveVal !== null ? JSON.stringify(effectiveVal, null, 2) : effectiveVal ?? ''}
                  onChange={(e) => {
                    try {
                      const parsed = JSON.parse(e.target.value)
                      handleParamChange(propKey, parsed)
                    } catch {
                      handleParamChange(propKey, e.target.value)
                    }
                  }}
                  placeholder={field.placeholder || (field.description || '{\n  "key": "value"\n}')}
                />
              ) : fieldType === 'list' ? (
                /* ARRAY (newline or JSON separated) */
                <textarea
                  id={`dncp-input-${propKey}`}
                  className="dncp-input dncp-textarea"
                  aria-invalid={error ? 'true' : undefined}
                  value={listToText(val ?? field.default)}
                  onChange={(e) => {
                    const raw = e.target.value
                    handleParamChange(propKey, raw.trim() === '' ? [] : parseListText(raw))
                  }}
                  placeholder={field.placeholder || 'One item per line; object items as JSON'}
                />
              ) : (
                /* STRING / EXPRESSION */
                <MappingField
                  id={`dncp-input-${propKey}`}
                  ariaInvalid={Boolean(error)}
                  schema={propDef}
                  value={val ?? field.default ?? ''}
                  onChange={(newVal) => handleParamChange(propKey, newVal)}
                  path={propKey}
                  mapping={mapping}
                  onPreview={onPreview}
                  placeholder={field.placeholder || undefined}
                  showLabel={false}
                />
              )}

              {error ? (
                <span className="dncp-field-error" role="alert" data-testid={`dncp-error-${propKey}`}>
                  {error}
                </span>
              ) : (
                field.description &&
                fieldType !== 'boolean' && <span className="dncp-field-hint">{field.description}</span>
              )}
            </div>
          )
        })}

        {mainFields.length === 0 && (
          <div style={{ padding: '16px 0', textAlign: 'center', color: 'var(--muted, #64748b)', fontSize: '12px' }}>
            No required parameters for this operation. Optional request settings are under Advanced Options.
          </div>
        )}
      </div>

      {/* 4. ADVANCED SETTINGS — schema-driven advanced fields + error strategy */}
      <CollapsibleSection title="Advanced Options & Error Strategy" defaultOpen={false}>
        <div style={{ display: 'flex', flexDirection: 'column', gap: '12px', padding: '6px 0' }}>
          {advancedFields.map((field) => {
            const val = params[field.name]
            const effectiveVal = val === undefined ? field.default : val
            const error = fieldErrors[field.name]
            return (
              <div key={field.name} className={`dncp-field-wrapper${error ? ' dncp-field-invalid' : ''}`}>
                <label className="dncp-field-label" htmlFor={`dncp-input-${field.name}`}>
                  {field.title}
                  {(field.required || (currentOpMeta.required || []).includes(field.name)) && (
                    <span className="dncp-required-mark">*</span>
                  )}
                </label>
                {field.type === 'boolean' ? (
                  <label className="dncp-toggle-row">
                    <input
                      type="checkbox"
                      className="dncp-toggle-input"
                      checked={Boolean(val ?? field.default)}
                      onChange={(e) => handleParamChange(field.name, e.target.checked)}
                    />
                    <span style={{ fontSize: '13px' }}>{field.description || 'Enable option'}</span>
                  </label>
                ) : field.type === 'json' || field.type === 'object' ? (
                  <textarea
                    id={`dncp-input-${field.name}`}
                    className="dncp-input dncp-textarea"
                    aria-invalid={error ? 'true' : undefined}
                    value={effectiveVal === null ? 'null' : typeof effectiveVal === 'object' && effectiveVal !== null ? JSON.stringify(effectiveVal, null, 2) : effectiveVal ?? ''}
                    onChange={(e) => {
                      try {
                        handleParamChange(field.name, JSON.parse(e.target.value))
                      } catch {
                        handleParamChange(field.name, e.target.value)
                      }
                    }}
                    placeholder={field.placeholder || '{\n  "key": "value"\n}'}
                  />
                ) : field.type === 'list' ? (
                  <textarea
                    id={`dncp-input-${field.name}`}
                    className="dncp-input dncp-textarea"
                    aria-invalid={error ? 'true' : undefined}
                    value={listToText(val ?? field.default)}
                    onChange={(e) => {
                      const raw = e.target.value
                      handleParamChange(field.name, raw.trim() === '' ? [] : parseListText(raw))
                    }}
                    placeholder={field.placeholder || 'One item per line; object items as JSON'}
                  />
                ) : field.type === 'select' && optionsForField(field).length > 0 ? (
                  <select
                    id={`dncp-input-${field.name}`}
                    className="dncp-input"
                    value={val ?? field.default ?? ''}
                    onChange={(e) => handleParamChange(field.name, e.target.value)}
                  >
                    <option value="">-- select --</option>
                    {optionsForField(field).map((opt) => (
                      <option key={String(opt.value)} value={opt.value}>
                        {opt.label}
                      </option>
                    ))}
                  </select>
                ) : (
                  <input
                    type={field.type === 'number' ? 'number' : 'text'}
                    id={`dncp-input-${field.name}`}
                    className="dncp-input"
                    value={val ?? field.default ?? ''}
                    placeholder={field.placeholder || undefined}
                    min={field.minimum ?? undefined}
                    max={field.maximum ?? undefined}
                    step={field.type === 'number' ? 'any' : undefined}
                    onChange={(e) =>
                      handleParamChange(
                        field.name,
                        field.type === 'number'
                          ? e.target.value === ''
                            ? undefined
                            : Number(e.target.value)
                          : e.target.value,
                      )
                    }
                  />
                )}
                {error ? (
                  <span className="dncp-field-error" role="alert" data-testid={`dncp-error-${field.name}`}>
                    {error}
                  </span>
                ) : (
                  field.description && <span className="dncp-field-hint">{field.description}</span>
                )}
              </div>
            )
          })}

          <div className="dncp-field-wrapper">
            <label className="dncp-field-label">Retry Attempts on Failure</label>
            <input
              type="number"
              className="dncp-input"
              value={settings.retry_max_attempts ?? 0}
              onChange={(e) => handleSettingChange('retry_max_attempts', Number(e.target.value) || 0)}
              min={0}
              max={10}
            />
            <span className="dncp-field-hint">Automatically retries with exponential backoff on transient errors.</span>
          </div>

          <label className="dncp-toggle-row">
            <input
              type="checkbox"
              className="dncp-toggle-input"
              checked={Boolean(settings.continue_on_error)}
              onChange={(e) => handleSettingChange('continue_on_error', e.target.checked)}
            />
            <span style={{ fontSize: '13px' }}>Continue workflow execution on step error</span>
          </label>
        </div>
      </CollapsibleSection>

      {/* 4b. EXPECTED OUTPUT SHAPE for the selected operation */}
      {outputPreview && (
        <CollapsibleSection title="Expected Output Shape" defaultOpen={false}>
          <div className="dncp-output-schema" data-testid="dncp-output-schema">
            <p className="dncp-field-hint" style={{ marginBottom: '6px' }}>
              {currentOpMeta.description
                ? `${currentOpMeta.description} Returns:`
                : 'This operation returns:'}
            </p>
            <pre>{JSON.stringify(outputPreview, null, 2)}</pre>
          </div>
        </CollapsibleSection>
      )}

      {/* 5. EXECUTION PREVIEW */}
      <div className="dncp-test-bar" data-testid="dncp-preview-bar">
        <div>
          <div style={{ fontSize: '12px', fontWeight: 600 }}>Test & Preview Output</div>
          <div style={{ fontSize: '11px', color: 'var(--muted, #64748b)' }}>
            {errorCount > 0
              ? `${errorCount} field${errorCount === 1 ? '' : 's'} need attention before this step can run.`
              : 'Run step with current parameters and inspect output items.'}
          </div>
        </div>
        <button
          type="button"
          className="dncp-test-btn"
          onClick={handleTestStep}
          disabled={testing || executing || !onExecuteStep || errorCount > 0}
          title={
            errorCount > 0
              ? 'Fix the highlighted fields first'
              : onExecuteStep
                ? 'Run this step with the current parameters'
                : 'No execution endpoint is connected for this node'
          }
          data-testid="dncp-test-step-button"
        >
          {testing || executing ? 'Testing...' : 'Test Step'}
        </button>
      </div>

      {testError && (
        <div style={{ color: '#f43f5e', fontSize: '12px', padding: '8px', background: 'rgba(244,63,94,0.1)', borderRadius: '6px' }}>
          {testError}
        </div>
      )}

      {testResult && (
        <div className="dncp-preview-output" data-testid="dncp-preview-output">
          <div style={{ fontSize: '11px', fontWeight: 600, color: 'var(--muted, #64748b)', marginBottom: '4px' }}>
            Last Output Preview
          </div>
          <pre>{JSON.stringify(testResult, null, 2)}</pre>
        </div>
      )}

      <RevenueFieldMapper
        open={fieldMapperOpen}
        onClose={() => setFieldMapperOpen(false)}
        connectorKey={node?.type}
        objectName={crmObjectName}
        credentialId={credentialId}
        mapping={mapping}
        value={
          fieldMapIsRows
            ? (Array.isArray(params?.[fieldMapTarget]) && params[fieldMapTarget][0] && typeof params[fieldMapTarget][0] === 'object'
              ? params[fieldMapTarget][0]
              : {})
            : (params?.[fieldMapTarget] && typeof params[fieldMapTarget] === 'object' && !Array.isArray(params[fieldMapTarget])
              ? params[fieldMapTarget]
              : {})
        }
        targetLabel={fieldMapTarget}
        onApply={(mapped) => {
          if (fieldMapIsRows) {
            handleParamChange(fieldMapTarget, [mapped])
            return
          }
          const current = params?.[fieldMapTarget]
          handleParamChange(
            fieldMapTarget,
            current && typeof current === 'object' && !Array.isArray(current)
              ? { ...current, ...mapped }
              : mapped,
          )
        }}
      />
    </div>
  )
}
