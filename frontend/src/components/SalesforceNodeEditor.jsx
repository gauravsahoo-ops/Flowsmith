import { useState, useEffect, useMemo, useRef } from 'react'
import SalesforceAdditionalFields from './SalesforceAdditionalFields'
import SalesforceQueryBuilder, {
  buildSalesforceSoql,
  defaultSalesforceQueryFields,
} from './SalesforceQueryBuilder'
import SearchableSelect from './SearchableSelect'
import { getToken } from '../api'
import './CrmNodeEditor.css'

const RESOURCE_OPTIONS = [
  { value: 'Account', label: 'Account', desc: 'Represents an individual account, which is an organization or person involved with your business (such as customers, competitors, and partners)' },
  { value: 'Attachment', label: 'Attachment', desc: 'Represents a file that a has uploaded and attached to a parent object' },
  { value: 'Case', label: 'Case', desc: 'Represents a case, which is a customer issue or problem' },
  { value: 'Contact', label: 'Contact', desc: 'Represents a contact, which is an individual associated with an account' },
  { value: 'CustomObject', label: 'Custom Object', desc: 'Represents a custom object' },
  { value: 'Document', label: 'Document', desc: 'Represents a document' },
  { value: 'Flow', label: 'Flow', desc: 'Represents an autolaunched flow' },
  { value: 'Lead', label: 'Lead', desc: 'Represents a prospect or potential' },
  { value: 'Opportunity', label: 'Opportunity', desc: 'Represents an opportunity, which is a sale or pending deal' },
  { value: 'Search', label: 'Search', desc: 'Search records, run SOQL queries, list objects, and inspect org limits' },
  { value: 'Task', label: 'Task', desc: 'Represents a business activity such as making a phone call or other to-do items. In the user interface, and records are collectively referred to as activities.' },
  { value: 'User', label: 'User', desc: 'Represents a person, which is one user in system' },
  { value: 'CustomApiCall', label: 'Custom API Call', desc: 'Make a custom API call to Salesforce' },
]

// Curated 9 + search/flow/list/bulk fallbacks — backend ids
const ALL_OPS = {
  add_note: { label: 'Add Note', hint: 'Add a note to this record', backend: 'add_note' },
  add_comment: { label: 'Add Comment', hint: 'Add a comment to a case', backend: 'add_comment' },
  add_to_campaign: { label: 'Add to Campaign', hint: 'Add this contact or lead to a campaign', backend: 'add_to_campaign' },
  upload_document: { label: 'Upload Document', hint: 'Upload a base64-encoded file as a Salesforce document', backend: 'upload_document' },
  create: { label: 'Create', hint: 'Create a record', backend: 'create' },
  upsert: { label: 'Create or Update', hint: 'Create a new record, or update the current one if it already exists (upsert)', backend: 'upsert' },
  delete: { label: 'Delete', hint: 'Delete a record', backend: 'delete' },
  get: { label: 'Get', hint: 'Get a record', backend: 'get' },
  query: { label: 'Get Many', hint: 'Get many records', backend: 'query' },
  get_many: { label: 'Get Many', hint: 'Get many records', backend: 'query' },
  describe: { label: 'Get Summary', hint: "Returns an overview of the object's metadata", backend: 'describe' },
  update: { label: 'Update', hint: 'Update a record', backend: 'update' },
  custom_api_call: { label: 'Custom API Call', hint: 'Make a custom API call', backend: 'custom_api_call' },
  flow_invoke: { label: 'Invoke Flow', hint: 'Invoke an autolaunched Flow', backend: 'flow_invoke' },
  search: { label: 'Search', hint: 'Search records', backend: 'search' },
  list: { label: 'List Objects', hint: 'List all objects', backend: 'list' },
  org_limits: { label: 'Org Limits', hint: 'Inspect Salesforce org API and storage limits', backend: 'org_limits' },
  bulk: { label: 'Bulk Ingest', hint: 'High-volume batch ingest of records into Salesforce via Bulk API 2.0', backend: 'bulk' },
}

export default function SalesforceNodeEditor({ node, onParamsChange, mapping = [], onPreview }) {
  const params = node.parameters || {}
  const paramsRef = useRef(params)
  paramsRef.current = params
  const rawOperation = params.operation || ''
  const objectName = params.object_name || ''
  const rawResource = params.resource
  const resource = (!rawResource || rawResource === 'Record' || rawResource === 'Other')
    ? (['Account','Contact','Lead','Opportunity','Case','Task'].includes(objectName) && objectName !== 'Record' ? objectName : (objectName && objectName !== 'Record') ? 'CustomObject' : 'Account')
    : rawResource

  const [matrix, setMatrix] = useState(null)
  const [showAdvanced, setShowAdvanced] = useState(false)

  // Auto-heal legacy nodes that had 'Record' as resource or object_name
  useEffect(() => {
    if (params.resource === 'Record' || params.object_name === 'Record') {
      onParamsChange({
        ...paramsRef.current,
        resource: params.resource === 'Record' ? 'Account' : params.resource,
        object_name: params.object_name === 'Record' ? 'Account' : params.object_name,
      })
    }
  }, [params.resource, params.object_name, onParamsChange])

  useEffect(() => {
    const headers = { Authorization: `Bearer ${getToken()}` }
    fetch('/api/connectors/salesforce/resources', { headers }).then(r => r.json()).then(j => {
      if (j.data?.resources) setMatrix(j.data.resources)
    }).catch(() => {})
  }, [])

  // Valid backend ops for current resource (single source)
  const validBackendOps = useMemo(() => {
    if (matrix && matrix[resource]) return matrix[resource]
    if (resource === 'Search') return ['search','query','list','org_limits']
    if (resource === 'Flow') return ['flow_invoke','custom_api_call']
    if (resource === 'CustomApiCall') return ['custom_api_call']
    if (resource === 'User') return ['get','query','describe']
    if (resource === 'Document') return ['upload_document','create','delete','get','query','describe']
    if (resource === 'Attachment') return ['create','delete','get','query','describe']
    if (resource === 'Account') return ['add_note','create','upsert','delete','get','query','describe','update','bulk','custom_api_call']
    if (resource === 'Case') return ['add_note','add_comment','create','upsert','delete','get','query','describe','update']
    if (resource === 'Contact' || resource === 'Lead') return ['add_note','add_to_campaign','create','upsert','delete','get','query','describe','update','bulk']
    if (resource === 'Opportunity') return ['add_note','create','upsert','delete','get','query','describe','update']
    if (resource === 'Task') return ['add_note','create','upsert','delete','get','query','describe','update']
    return ['add_note','create','upsert','delete','get','query','describe','update','bulk','custom_api_call']
  }, [matrix, resource])

  // Map backend ids to curated display values for dropdown
  const operationOptions = useMemo(() => {
    const opts = []
    const seenVal = new Set()
    for (const backendOp of validBackendOps) {
      const curatedVal = backendOp === 'query' ? 'get_many' : backendOp
      if (seenVal.has(curatedVal)) continue
      seenVal.add(curatedVal)
      const meta = ALL_OPS[curatedVal] || ALL_OPS[backendOp] || { label: backendOp, hint: '', backend: backendOp }
      opts.push({
        value: curatedVal,
        label: meta.label || backendOp,
        hint: meta.hint || '',
        backend: meta.backend || backendOp,
      })
    }
    return opts
  }, [validBackendOps])

  // Normalize raw operation to curated value for display
  const operation = useMemo(() => {
    if (!rawOperation) return operationOptions[0]?.value || 'create'
    if (operationOptions.some(o => o.value === rawOperation)) return rawOperation
    // Map backend ids to curated
    if (rawOperation === 'query') return 'get_many'
    if (rawOperation === 'describe') return 'describe'
    if (rawOperation === 'custom_api_call') return 'custom_api_call'
    if (rawOperation === 'flow_invoke') return 'flow_invoke'
    if (rawOperation === 'search') return 'search'
    // Legacy execute → default to first valid
    if (rawOperation === 'execute' || rawOperation === '') return operationOptions[0]?.value || 'create'
    return rawOperation
  }, [rawOperation, operationOptions])


  const getTargetObject = (res, objName) => {
    if (res === 'CustomObject') return objName || 'Recruitment__c'
    if (res === 'Search') return objName || 'Account'
    if (res === 'CustomApiCall' || res === 'Flow') return objName || res
    return objName || res
  }

  const handleChange = (key, value) => {
    const next = { ...params, [key]: value }
    // Keep SOQL in sync when the object name changes while editing a query.
    if (key === 'object_name' && (params.operation === 'get_many' || params.operation === 'query')) {
      const fallback = params.resource === 'CustomObject'
        ? 'Recruitment__c'
        : params.resource === 'Search' ? 'Account' : (params.resource || 'Account')
      const target = value || fallback
      if (next.query_mode === 'conditions') {
        next.soql = buildSalesforceSoql({ ...next, object_name: target }, target)
      } else if (next.soql && next.soql.includes('FROM')) {
        next.soql = next.soql.replace(/FROM\s+\S+/i, `FROM ${target}`)
      } else {
        const fields = target === 'Account' ? 'Id, Name, Type, LastModifiedDate' : 'Id, Name'
        next.soql = `SELECT ${fields} FROM ${target}`
      }
    }
    onParamsChange(next)
  }

  const handleOperationChange = (val) => {
    const next = { ...params, operation: val, resource }
    const targetObj = getTargetObject(resource, objectName)
    if (val === 'add_note') {
      const legacy = next.record && typeof next.record === 'object' ? next.record : {}
      if (next.parent_id === undefined) next.parent_id = legacy.ParentId || legacy.parent_id || ''
      if (next.title === undefined) next.title = legacy.Title || legacy.title || ''
      if (next.body === undefined) next.body = legacy.Body || legacy.body || ''
    } else if (val === 'add_comment') {
      if (!next.parent_id) next.parent_id = params.parent_id || ''
    } else if (val === 'add_to_campaign') {
      if (!next.record_id && params.record_id) next.record_id = params.record_id
    } else if (val === 'upload_document') {
      if (!next.title) next.title = params.title || ''
    } else if (val === 'create') {
      if ((next.object_name || '').toLowerCase() === 'note') next.object_name = resource === 'CustomObject' ? '' : resource
      if (!next.record || typeof next.record !== 'object') next.record = { Name: '' }
      // Strip Id from record - Salesforce rejects create when Id is in the body
      if (next.record && typeof next.record === 'object') {
        const cleaned = { ...next.record }
        delete cleaned.Id
        delete cleaned.id
        next.record = cleaned
      }
    } else if (val === 'get_many' || val === 'query') {
      const fields = targetObj === 'Account' ? 'Id, Name, Type, LastModifiedDate' : 'Id, Name'
      next.query_mode = next.query_mode || 'soql'
      if (next.query_mode === 'conditions') {
        if (!next.fields) next.fields = defaultSalesforceQueryFields(targetObj)
        next.soql = buildSalesforceSoql(next, targetObj)
      } else if (resource === 'CustomObject' || !next.soql || next.soql.includes('FROM Account') || next.soql.includes('LIMIT')) {
        next.soql = `SELECT ${fields} FROM ${targetObj}`
        next.max_pages = 100
      }
    } else if (val === 'custom_api_call') {
      next.resource = resource
      if (!next.custom_api_url) next.custom_api_url = '/services/data/v63.0/sobjects/Account'
      if (!next.custom_api_method) next.custom_api_method = 'GET'
    } else if (val === 'flow_invoke') {
      next.resource = 'Flow'
      if (!next.flow_api_name) next.flow_api_name = ''
    } else if (val === 'describe') {
      if (!next.object_name) next.object_name = resource === 'CustomObject' ? '' : resource
    } else if (val === 'search') {
      next.resource = 'Search'
      if (!next.object_name || next.object_name === 'Search') next.object_name = 'Lead'
      if (!next.search_field) next.search_field = 'Email'
    }
    onParamsChange(next)
  }

  const handleResourceChange = (val) => {
    let nextOp = params.operation
    const newValid = matrix?.[val] || (val === 'Search' ? ['search','query','list','org_limits'] : val === 'Flow' ? ['flow_invoke'] : ['create','upsert','delete','get','query','describe','update'])
    const curatedForNew = newValid.includes('query') ? 'get_many' : newValid[0]
    const isValid = newValid.includes(ALL_OPS[nextOp]?.backend || nextOp) || newValid.includes(nextOp) || (val === 'Account' && nextOp === 'add_note')
    if (!isValid) nextOp = curatedForNew || newValid[0] || 'create'
    if (val === 'CustomObject') {
      const target = objectName || 'Recruitment__c'
      const fields = target === 'Account' ? 'Id, Name, Type, LastModifiedDate' : 'Id, Name'
      const soql = `SELECT ${fields} FROM ${target}`
      onParamsChange({ ...params, resource: val, object_name: objectName || '', operation: nextOp, soql })
    } else if (val === 'CustomApiCall') {
      onParamsChange({ ...params, resource: val, object_name: '', operation: 'custom_api_call', custom_api_url: params.custom_api_url || '/services/data/v63.0/sobjects/Account' })
    } else if (val === 'Search') {
      const isQueryOp = nextOp === 'get_many' || nextOp === 'query'
      const target = isQueryOp ? 'Account' : 'Lead'
      const fields = 'Id, Name'
      const soql = isQueryOp ? `SELECT ${fields} FROM Account` : params.soql
      onParamsChange({ ...params, resource: val, object_name: target, operation: nextOp, ...(soql ? { soql } : {}) })
    } else if (val === 'Flow') {
      onParamsChange({ ...params, resource: val, object_name: val, operation: 'flow_invoke' })
    } else {
      const target = val
      const fields = target === 'Account' ? 'Id, Name, Type, LastModifiedDate' : 'Id, Name'
      const soql = (nextOp === 'get_many' || nextOp === 'query') ? `SELECT ${fields} FROM ${target}` : params.soql
      onParamsChange({ ...params, resource: val, object_name: val, operation: nextOp, ...(soql ? { soql } : {}) })
    }
  }

  // Auto-fix stale SOQL that still points to Account when Custom Object is Recruitment__c (critical bug)
  const currentSoql = params.soql
  useEffect(() => {
    if (
      (operation === 'get_many' || operation === 'query')
      && (params.query_mode || 'soql') !== 'conditions'
      && resource === 'CustomObject' && objectName && currentSoql
    ) {
      const expectedFrom = `FROM ${objectName}`
      if (!currentSoql.includes(expectedFrom)) {
        const fields = objectName === 'Account' ? 'Id, Name, Type, LastModifiedDate' : 'Id, Name'
        const newSoql = `SELECT ${fields} FROM ${objectName}`
        // Only update if SOQL is generic Account fallback
        if (currentSoql.includes('FROM Account') || currentSoql.includes('FROM My_Object__c')) {
          onParamsChange({ ...paramsRef.current, soql: newSoql })
        }
      }
    }
  }, [resource, objectName, operation, currentSoql, params.query_mode, onParamsChange])

  const queryTarget = resource === 'CustomObject'
    ? (objectName || 'Recruitment__c')
    : resource === 'Search'
      ? (objectName || 'Account')
      : (objectName || resource || 'Account')
  const queryMode = params.query_mode || 'soql'

  const handleQueryModeChange = (mode) => {
    const next = { ...params, query_mode: mode }
    if (mode === 'conditions') {
      if (!next.fields) next.fields = defaultSalesforceQueryFields(queryTarget)
      next.soql = buildSalesforceSoql({ ...next, object_name: queryTarget }, queryTarget)
    }
    onParamsChange(next)
  }

  const handleDocumentFile = (event) => {
    const file = event.target.files && event.target.files[0]
    if (!file) return
    const reader = new FileReader()
    reader.onload = () => {
      const text = String(reader.result || '')
      const comma = text.indexOf(',')
      const base64 = comma >= 0 ? text.slice(comma + 1) : ''
      onParamsChange({
        ...paramsRef.current,
        filename: file.name,
        title: paramsRef.current.title || file.name.replace(/\.[^.]+$/, ''),
        content_base64: base64,
      })
    }
    reader.readAsDataURL(file)
  }

  const isConvenienceOp = ['add_note', 'add_comment', 'add_to_campaign', 'upload_document'].includes(operation)

  return (
    <div className="sf-editor">
      <div className="sf-field">
        <label>
          <span>Resource <span className="required-badge">*</span></span>
          <SearchableSelect value={resource} onChange={handleResourceChange} options={RESOURCE_OPTIONS} placeholder="Select resource…" />
          <span className="hint">{RESOURCE_OPTIONS.find(r => r.value === resource)?.desc || ''}</span>
        </label>
      </div>

      {!(resource === 'Search' && !['search', 'query', 'get_many'].includes(operation)) && !isConvenienceOp && (
      <div className="sf-field">
        <label>
          <span>Object {resource !== 'CustomApiCall' && resource !== 'Flow' && !(resource === 'Search' && operation !== 'search') && <span className="required-badge">*</span>}</span>
          {resource === 'CustomObject' ? (
            <input type="text" value={objectName} onChange={e => handleChange('object_name', e.target.value)} placeholder="My_Object__c" style={{ flex: 1 }} />
          ) : resource === 'CustomApiCall' ? (
            <input type="text" value={params.custom_api_url || ''} onChange={e => handleChange('custom_api_url', e.target.value)} placeholder="/services/data/v63.0/sobjects/Account" style={{ flex: 1 }} />
          ) : resource === 'Flow' ? (
            <input type="text" value={params.flow_api_name || ''} onChange={e => handleChange('flow_api_name', e.target.value)} placeholder="My_Flow" style={{ flex: 1 }} />
          ) : resource === 'Search' ? (
            <input type="text" value={objectName} onChange={e => handleChange('object_name', e.target.value)} placeholder={operation === 'search' ? 'Lead' : 'Account'} style={{ flex: 1 }} />
          ) : (
            <div style={{ display: 'flex', gap: 6 }}>
              <input type="text" value={objectName} onChange={e => handleChange('object_name', e.target.value)} placeholder={resource} style={{ flex: 1 }} />
            </div>
          )}
          <span className="hint">
            {resource === 'CustomObject' ? 'Custom object API name, e.g. My_Object__c' : resource === 'CustomApiCall' ? 'Custom Salesforce API endpoint' : resource === 'Flow' ? 'Flow API name' : resource === 'Search' ? (operation === 'search' ? 'Object API name to search, e.g. Lead' : 'Object API name used in the SOQL FROM clause') : `API name for ${resource}, e.g. ${resource}`}
          </span>
        </label>
      </div>
      )}

      <div className="sf-field">
        <label>
          <span>Operation <span className="required-badge">*</span></span>
          <SearchableSelect
            value={operation}
            onChange={handleOperationChange}
            options={
              !operationOptions.some(o => o.value === operation) && operation
                ? [...operationOptions, { value: operation, label: `${operation} (legacy)` }]
                : operationOptions
            }
            placeholder="Select operation…"
          />
          <span className="hint">{operationOptions.find(o => o.value === operation)?.hint || ALL_OPS[operation]?.hint || ''}</span>
        </label>
      </div>

      <div className="sf-primary">
        {operation === 'add_note' && (
          <>
            <label><span>Parent record ID <span className="required-badge">*</span></span><input type="text" value={params.parent_id ?? params.record?.ParentId ?? ''} onChange={e => handleChange('parent_id', e.target.value)} placeholder="001..." /></label>
            <label><span>Title <span className="required-badge">*</span></span><input type="text" value={params.title ?? params.record?.Title ?? ''} onChange={e => handleChange('title', e.target.value)} placeholder="Note title" /></label>
            <label><span>Body</span><textarea value={params.body ?? params.record?.Body ?? ''} onChange={e => handleChange('body', e.target.value)} placeholder="Note content" rows={2} /></label>
          </>
        )}
        {operation === 'add_comment' && (
          <>
            <label><span>Case ID <span className="required-badge">*</span></span><input type="text" value={params.parent_id ?? ''} onChange={e => handleChange('parent_id', e.target.value)} placeholder="500..." /></label>
            <label><span>Comment body <span className="required-badge">*</span></span><textarea value={params.comment_body ?? ''} onChange={e => handleChange('comment_body', e.target.value)} placeholder="Comment text" rows={3} /></label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 8 }}><input type="checkbox" checked={params.is_published ?? true} onChange={e => handleChange('is_published', e.target.checked)} /><span>Published</span></label>
          </>
        )}
        {operation === 'add_to_campaign' && (
          <>
            <label><span>Campaign ID <span className="required-badge">*</span></span><input type="text" value={params.campaign_id ?? ''} onChange={e => handleChange('campaign_id', e.target.value)} placeholder="701..." /></label>
            <label><span>{resource === 'Lead' ? 'Lead' : 'Contact'} ID <span className="required-badge">*</span></span><input type="text" value={params.record_id ?? ''} onChange={e => handleChange('record_id', e.target.value)} placeholder={resource === 'Lead' ? '00Q...' : '003...'} /></label>
            <label><span>Member status</span><input type="text" value={params.status ?? ''} onChange={e => handleChange('status', e.target.value)} placeholder="Sent / Response Received" /></label>
            <label><span>Member type</span>
              <select value={params.member_type ?? ''} onChange={e => handleChange('member_type', e.target.value)}>
                <option value="">Auto ({resource === 'Lead' ? 'Lead' : 'Contact'})</option>
                <option value="Contact">Contact</option>
                <option value="Lead">Lead</option>
              </select>
            </label>
          </>
        )}
        {operation === 'upload_document' && (
          <>
            <label><span>Pick a file (optional)</span><input type="file" onChange={handleDocumentFile} data-testid="sf-document-file" /></label>
            <label><span>Title <span className="required-badge">*</span></span><input type="text" value={params.title ?? ''} onChange={e => handleChange('title', e.target.value)} placeholder="Contract" /></label>
            <label><span>File name <span className="required-badge">*</span></span><input type="text" value={params.filename ?? ''} onChange={e => handleChange('filename', e.target.value)} placeholder="contract.pdf" /></label>
            <label><span>Content (base64) <span className="required-badge">*</span></span><textarea value={params.content_base64 ?? ''} onChange={e => handleChange('content_base64', e.target.value)} placeholder="JVBERi0xLjQK..." rows={3} /></label>
            <label><span>Parent record ID (optional)</span><input type="text" value={params.parent_id ?? ''} onChange={e => handleChange('parent_id', e.target.value)} placeholder="001..." /></label>
            <label><span>Description</span><input type="text" value={params.description ?? ''} onChange={e => handleChange('description', e.target.value)} /></label>
          </>
        )}
        {['get', 'delete', 'update'].includes(operation) && (
          <label><span>Record ID <span className="required-badge">*</span></span><input type="text" value={params.record_id || ''} onChange={e => handleChange('record_id', e.target.value)} placeholder="a0B..." /></label>
        )}
        {operation === 'upsert' && (
          <>
            <label><span>External ID field <span className="required-badge">*</span></span><input type="text" value={params.external_id_field || ''} onChange={e => handleChange('external_id_field', e.target.value)} placeholder="Legacy_Id__c" /></label>
            <label><span>External ID value <span className="required-badge">*</span></span><input type="text" value={params.external_id || ''} onChange={e => handleChange('external_id', e.target.value)} placeholder="12345" /></label>
          </>
        )}
        {(operation === 'get_many' || operation === 'query') && (
          <>
            <label>
              <span>Updated since (time period or timestamp)</span>
              <input
                type="text"
                value={params.updated_since ?? ''}
                onChange={e => handleChange('updated_since', e.target.value)}
                placeholder="10m, 2h, 1d, or 2026-12-19T09:30:00Z"
              />
              <span className="hint">
                Only return records with LastModifiedDate at or after this time. Use a relative
                period like 10m/2h/1d, an ISO timestamp, or epoch. Leave empty to return all
                records from day 1 (1970-01-01).
              </span>
            </label>
            <label>
              <span>Query mode</span>
              <select
                value={queryMode}
                onChange={e => handleQueryModeChange(e.target.value)}
                data-testid="sf-query-mode"
              >
                <option value="soql">SOQL query</option>
                <option value="conditions">Visual conditions</option>
              </select>
            </label>
            {queryMode === 'conditions' ? (
              <SalesforceQueryBuilder
                params={params}
                objectName={queryTarget}
                onParamsChange={onParamsChange}
                mapping={mapping}
                onPreview={onPreview}
              />
            ) : (
              <label><span>SOQL query <span className="required-badge">*</span></span><textarea value={params.soql || ''} onChange={e => handleChange('soql', e.target.value)} placeholder={resource === 'Account' ? 'SELECT Id, Name, Type, LastModifiedDate FROM Account' : resource === 'Search' ? 'SELECT Id, Name FROM Account' : `SELECT Id, Name FROM ${resource === 'CustomObject' ? 'My_Object__c' : resource}`} rows={3} /></label>
            )}
          </>
        )}

        {operation === 'search' && (
          <>
            <label><span>Search field <span className="required-badge">*</span></span><input type="text" value={params.search_field || ''} onChange={e => handleChange('search_field', e.target.value)} placeholder="Email" /></label>
            <label><span>Search value <span className="required-badge">*</span></span><input type="text" value={params.search_value || ''} onChange={e => handleChange('search_value', e.target.value)} placeholder="{{ $json.email }}" /></label>
          </>
        )}
        {operation === 'custom_api_call' && (
          <>
            <label><span>Method <span className="required-badge">*</span></span>
              <select value={params.custom_api_method || 'GET'} onChange={e => handleChange('custom_api_method', e.target.value)}>
                <option value="GET">GET</option><option value="POST">POST</option><option value="PUT">PUT</option><option value="PATCH">PATCH</option><option value="DELETE">DELETE</option>
              </select>
            </label>
            <label><span>Path <span className="required-badge">*</span></span><input type="text" value={params.custom_api_url || ''} onChange={e => handleChange('custom_api_url', e.target.value)} placeholder="/services/data/v63.0/sobjects/Account" /></label>
            <label><span>Body (JSON)</span><textarea value={typeof params.custom_api_body === 'string' ? params.custom_api_body : JSON.stringify(params.custom_api_body || {}, null, 2)} onChange={e => { try { handleChange('custom_api_body', JSON.parse(e.target.value)) } catch { handleChange('custom_api_body', e.target.value) } }} placeholder='{"Name":"Acme"}' rows={3} /></label>
          </>
        )}
        {operation === 'flow_invoke' && (
          <>
            <label><span>Flow API Name <span className="required-badge">*</span></span><input type="text" value={params.flow_api_name || ''} onChange={e => handleChange('flow_api_name', e.target.value)} placeholder="My_Flow" /></label>
            <label><span>Flow Inputs (JSON)</span><textarea value={typeof params.flow_inputs === 'string' ? params.flow_inputs : JSON.stringify(params.flow_inputs || {}, null, 2)} onChange={e => { try { handleChange('flow_inputs', JSON.parse(e.target.value)) } catch { handleChange('flow_inputs', e.target.value) } }} placeholder='{"myVar":"value"}' rows={3} /></label>
          </>
        )}
        {operation === 'bulk' && (
          <>
            <label><span>Bulk operation <span className="required-badge">*</span></span>
              <select value={params.bulk_operation || 'insert'} onChange={e => handleChange('bulk_operation', e.target.value)}>
                <option value="insert">Insert</option><option value="update">Update</option><option value="upsert">Upsert</option><option value="delete">Delete</option>
              </select>
            </label>
            {(params.bulk_operation === 'upsert' || (!params.bulk_operation && false)) && (
              <label>
                <span>External ID field <span className="required-badge">*</span></span>
                <input
                  type="text"
                  value={params.external_id_field || ''}
                  onChange={e => handleChange('external_id_field', e.target.value)}
                  placeholder={resource === 'Contact' || resource === 'Lead' ? 'Email (or Id / Custom_Id__c)' : 'Id or Custom_Id__c'}
                />
                <span className="hint" style={{ fontSize: 11, color: 'var(--text-muted)' }}>
                  API name of the unique/external ID field to match existing records against (e.g. Email, Id, or a custom External ID field).
                </span>
              </label>
            )}
            <label><span>Records</span><textarea value={typeof params.records === 'string' ? params.records : JSON.stringify(params.records || [], null, 2)} onChange={e => { try { handleChange('records', JSON.parse(e.target.value)) } catch { handleChange('records', e.target.value) } }} placeholder='[{"Name": "Acme"}]' rows={4} /></label>
          </>
        )}
      </div>

      {['create', 'update', 'upsert'].includes(operation) && (
        <SalesforceAdditionalFields node={node} onParamsChange={onParamsChange} mapping={mapping} onPreview={onPreview} />
      )}

      <div className="sf-advanced">
        <button type="button" className="sf-advanced-toggle" onClick={() => setShowAdvanced(v => !v)}>
          <span className="sf-caret">{showAdvanced ? '▾' : '▸'}</span>
          Advanced Options
        </button>
        {showAdvanced && (
          <div className="sf-advanced-body">
            <label><span>Timeout (seconds)</span><input type="number" min={1} value={params.timeout_seconds ?? 30} onChange={e => handleChange('timeout_seconds', Number(e.target.value))} /></label>
            {(operation === 'get_many' || operation === 'query') && (
              <label><span>Max pages (100 = unlimited)</span><input type="number" min={1} max={100} value={params.max_pages ?? 100} onChange={e => handleChange('max_pages', Number(e.target.value))} /></label>
            )}
            {['get', 'update', 'upsert', 'delete', 'search'].includes(operation) && (
              <label><span>Record fields (JSON)</span><textarea value={typeof params.record === 'string' ? params.record : JSON.stringify(params.record || {}, null, 2)} onChange={e => { try { handleChange('record', JSON.parse(e.target.value)) } catch { handleChange('record', e.target.value) } }} placeholder='{"Custom_Field__c": "value"}' rows={2} /><span className="hint">Rarely needed — use Additional Fields above.</span></label>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
