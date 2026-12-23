import { useState, useMemo } from 'react'
import SearchableSelect from './SearchableSelect'
import DynamicsCrmAdditionalFields from './DynamicsCrmAdditionalFields'
import './CrmNodeEditor.css'

const RESOURCE_OPTIONS = [
  { value: 'Contact', entity: 'contacts', label: 'Contact', desc: 'Represents an individual person such as a customer, partner, or contact' },
  { value: 'Account', entity: 'accounts', label: 'Account', desc: 'Represents a company or business customer account' },
  { value: 'Lead', entity: 'leads', label: 'Lead', desc: 'Represents a prospective customer or sales lead' },
  { value: 'Opportunity', entity: 'opportunities', label: 'Opportunity', desc: 'Represents a potential revenue-generating sale or deal' },
  { value: 'Case', entity: 'incidents', label: 'Case / Incident', desc: 'Represents a customer support case or incident' },
  { value: 'Task', entity: 'tasks', label: 'Task', desc: 'Represents a scheduled to-do item or CRM activity' },
  { value: 'SystemUser', entity: 'systemusers', label: 'System User', desc: 'Represents an internal Dynamics 365 / Dataverse system user' },
  { value: 'CustomTable', entity: '', label: 'Custom Table', desc: 'Specify any custom Dataverse table logical name (e.g. cr841_project)' },
  { value: 'Action', entity: '', label: 'Unbound Action', desc: 'Execute a Dataverse unbound custom action or function' },
]

const ALL_OPS = {
  create: { label: 'Create', hint: 'Create a new record in Dataverse' },
  update: { label: 'Update', hint: 'Update an existing record by GUID' },
  upsert: { label: 'Create or Update (Upsert)', hint: 'Create or update using a record ID GUID or an alternate key' },
  get: { label: 'Get', hint: 'Retrieve a single record by primary key GUID' },
  query: { label: 'Get Many (Query)', hint: 'Query records using OData filters, select, orderby, or FetchXML' },
  search: { label: 'Search', hint: 'Search records matching keyword across entity fields' },
  delete: { label: 'Delete', hint: 'Delete a record by primary key GUID' },
  execute_action: { label: 'Execute Action', hint: 'Execute an unbound custom action or function' },
  whoami: { label: 'Who Am I', hint: 'Return the current Dataverse user, business unit, and organization ids' },
  list_tables: { label: 'List Tables', hint: 'List Dataverse tables with logical name, display name, and entity set' },
  describe_entity: { label: 'Describe Entity', hint: 'Return field metadata for a Dataverse table' },
}

export default function DynamicsCrmNodeEditor({ node, onParamsChange, mapping = [], onPreview }) {
  const params = node.parameters || {}
  const rawOperation = (params.operation || 'create').toLowerCase()
  const rawEntity = (params.entity || 'contacts').toLowerCase()

  const [showAdvanced, setShowAdvanced] = useState(false)
  const [queryMode, setQueryMode] = useState((params.fetch_xml || params.fetchXml) ? 'fetchxml' : 'odata')

  // Identify resource matching current entity
  const resource = useMemo(() => {
    if (rawOperation === 'execute_action' || params.resource === 'Action') return 'Action'
    if (params.resource === 'CustomTable') return 'CustomTable'
    const found = RESOURCE_OPTIONS.find(r => r.entity && r.entity === rawEntity)
    if (found) return found.value
    return rawEntity ? 'CustomTable' : 'Contact'
  }, [rawEntity, rawOperation, params.resource])

  // Operation options based on resource
  const operationOptions = useMemo(() => {
    if (resource === 'Action') {
      return [{ value: 'execute_action', label: 'Execute Action', hint: ALL_OPS.execute_action.hint }]
    }
    return [
      { value: 'create', label: ALL_OPS.create.label, hint: ALL_OPS.create.hint },
      { value: 'update', label: ALL_OPS.update.label, hint: ALL_OPS.update.hint },
      { value: 'upsert', label: ALL_OPS.upsert.label, hint: ALL_OPS.upsert.hint },
      { value: 'get', label: ALL_OPS.get.label, hint: ALL_OPS.get.hint },
      { value: 'query', label: ALL_OPS.query.label, hint: ALL_OPS.query.hint },
      { value: 'search', label: ALL_OPS.search.label, hint: ALL_OPS.search.hint },
      { value: 'delete', label: ALL_OPS.delete.label, hint: ALL_OPS.delete.hint },
      { value: 'execute_action', label: ALL_OPS.execute_action.label, hint: ALL_OPS.execute_action.hint },
      { value: 'whoami', label: ALL_OPS.whoami.label, hint: ALL_OPS.whoami.hint },
      { value: 'list_tables', label: ALL_OPS.list_tables.label, hint: ALL_OPS.list_tables.hint },
      { value: 'describe_entity', label: ALL_OPS.describe_entity.label, hint: ALL_OPS.describe_entity.hint },
    ]
  }, [resource])

  const operation = useMemo(() => {
    if (resource === 'Action') return 'execute_action'
    if (operationOptions.some(o => o.value === rawOperation)) return rawOperation
    return 'create'
  }, [resource, operationOptions, rawOperation])

  const handleChange = (key, value) => {
    const next = { ...params, [key]: value }
    onParamsChange(next)
  }

  // Entity-specific fields must not leak across tables: a Contact select
  // list or record payload sent to a custom table makes Dataverse reject the
  // whole request with HTTP 400.
  const withoutEntityFields = (base) => {
    const next = { ...base }
    for (const key of [
      'select', 'expand', 'orderby', 'filter', 'after',
      'data', 'record', 'record_id', 'key_field', 'key_value',
    ]) {
      delete next[key]
    }
    return next
  }

  const handleResourceChange = (val) => {
    if (val === resource) return
    const resOpt = RESOURCE_OPTIONS.find(r => r.value === val)
    const base = withoutEntityFields(params)
    if (val === 'Action') {
      onParamsChange({
        ...base,
        resource: 'Action',
        operation: 'execute_action',
        action_name: params.action_name || 'WhoAmI',
      })
    } else if (val === 'CustomTable') {
      onParamsChange({
        ...base,
        resource: 'CustomTable',
        entity: '',
        operation: operation === 'execute_action' ? 'query' : operation,
      })
    } else {
      const defaultEntity = resOpt?.entity || 'contacts'
      onParamsChange({
        ...base,
        resource: val,
        entity: defaultEntity,
        operation: operation === 'execute_action' ? 'create' : operation,
      })
    }
  }

  const handleOperationChange = (val) => {
    const next = { ...params, operation: val }
    if (val === 'execute_action' && !next.action_name) {
      next.action_name = 'WhoAmI'
    }
    if (val !== 'query') {
      delete next.fetch_xml
      delete next.fetchXml
    }
    onParamsChange(next)
  }

  const handleQueryModeChange = (mode) => {
    setQueryMode(mode)
    if (mode === 'odata' && (params.fetch_xml || params.fetchXml)) {
      const next = { ...params }
      delete next.fetch_xml
      delete next.fetchXml
      onParamsChange(next)
    }
  }

  // Raw Record JSON sync
  const rawRecordJson = useMemo(() => {
    const recordData = params.data !== undefined ? params.data : (params.record ?? {})
    if (typeof recordData === 'string') return recordData
    try {
      return JSON.stringify(recordData ?? {}, null, 2)
    } catch {
      return ''
    }
  }, [params.data, params.record])

  const handleRawRecordChange = (text) => {
    try {
      const parsed = JSON.parse(text)
      onParamsChange({ ...params, data: parsed, record: parsed })
    } catch {
      // Allow partial typing
      onParamsChange({ ...params, data: text, record: text })
    }
  }

  return (
    <div className="sf-editor">
      {/* 1. Resource Selector */}
      <div className="sf-field">
        <label>
          <span>Resource <span className="required-badge">*</span></span>
          <SearchableSelect
            value={resource}
            onChange={handleResourceChange}
            options={RESOURCE_OPTIONS}
            placeholder="Select resource…"
          />
          <span className="hint">{RESOURCE_OPTIONS.find(r => r.value === resource)?.desc || ''}</span>
        </label>
      </div>

      {/* 2. Table / Entity Logical Name */}
      {resource !== 'Action' && !['whoami', 'list_tables'].includes(operation) && (
        <div className="sf-field">
          <label>
            <span>Table / Entity Set Name <span className="required-badge">*</span></span>
            <input
              type="text"
              value={params.entity ?? (RESOURCE_OPTIONS.find(r => r.value === resource)?.entity || '')}
              onChange={e => handleChange('entity', e.target.value)}
              placeholder="e.g. contacts, accounts, or cr841_projects"
            />
            <span className="hint">
              {resource === 'CustomTable'
                ? 'Enter custom Dataverse table logical name (e.g. cr841_project or new_equipment)'
                : `Dataverse entity set name for ${resource} (e.g. ${RESOURCE_OPTIONS.find(r => r.value === resource)?.entity || 'contacts'})`}
            </span>
          </label>
        </div>
      )}

      {/* 3. Operation Selector */}
      <div className="sf-field">
        <label>
          <span>Operation <span className="required-badge">*</span></span>
          <SearchableSelect
            value={operation}
            onChange={handleOperationChange}
            options={operationOptions}
            placeholder="Select operation…"
          />
          <span className="hint">{operationOptions.find(o => o.value === operation)?.hint || ''}</span>
        </label>
      </div>

      {/* 4. Primary Operation Inputs */}
      <div className="sf-primary">
        {/* Updated since filter for query/search */}
        {(operation === 'query' || operation === 'search') && (
          <label>
            <span>Updated since (time period or timestamp)</span>
            <input
              type="text"
              value={params.updated_since ?? ''}
              onChange={e => handleChange('updated_since', e.target.value)}
              placeholder="10m, 2h, 1d, or 2026-12-19T09:30:00Z"
            />
            <span className="hint">
              Only return records with modifiedon at or after this time. Use a relative period
              like 10m/2h/1d, an ISO timestamp, or epoch. Leave empty to return all records from
              day 1 (1970-01-01).
            </span>
          </label>
        )}

        {/* Record ID for Get, Update, Delete */}
        {['get', 'update', 'delete'].includes(operation) && (
          <label>
            <span>Record ID (GUID) <span className="required-badge">*</span></span>
            <input
              type="text"
              value={params.record_id || ''}
              onChange={e => handleChange('record_id', e.target.value)}
              placeholder="00000000-0000-0000-0000-000000000000"
            />
            <span className="hint">The primary key GUID of the Dataverse record.</span>
          </label>
        )}

        {/* Primary-key GUID or Alternate Key for Upsert */}
        {operation === 'upsert' && (
          <>
            <label>
              <span>Record ID (GUID) <span className="hint">(optional)</span></span>
              <input
                type="text"
                value={params.record_id || ''}
                onChange={e => handleChange('record_id', e.target.value)}
                placeholder="00000000-0000-0000-0000-000000000000"
              />
              <span className="hint">Upsert by primary key GUID. Leave empty to use an alternate key instead.</span>
            </label>
            <label>
              <span>Alternate Key Field <span className="hint">(when no Record ID)</span></span>
              <input
                type="text"
                value={params.key_field || ''}
                onChange={e => handleChange('key_field', e.target.value)}
                placeholder="emailaddress1 or cr841_externalid"
              />
              <span className="hint">Name of the alternate key column defined on the table.</span>
            </label>
            <label>
              <span>Alternate Key Value</span>
              <input
                type="text"
                value={params.key_value || ''}
                onChange={e => handleChange('key_value', e.target.value)}
                placeholder="john@contoso.com"
              />
              <span className="hint">Value of the alternate key to match an existing record.</span>
            </label>
          </>
        )}

        {/* Query (OData or FetchXML) */}
        {operation === 'query' && (
          <>
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
              <span style={{ fontSize: 12, fontWeight: 600 }}>Query Mode</span>
              <div className="map-mode-toggle">
                <button
                  type="button"
                  className={`map-mode-btn ${queryMode === 'odata' ? 'active' : ''}`}
                  onClick={() => handleQueryModeChange('odata')}
                >
                  OData Filters
                </button>
                <button
                  type="button"
                  className={`map-mode-btn ${queryMode === 'fetchxml' ? 'active' : ''}`}
                  onClick={() => handleQueryModeChange('fetchxml')}
                >
                  FetchXML
                </button>
              </div>
            </div>

            {queryMode === 'odata' ? (
              <>
                <label>
                  <span>Filter Query ($filter)</span>
                  <input
                    type="text"
                    value={params.filter || ''}
                    onChange={e => handleChange('filter', e.target.value)}
                    placeholder="statecode eq 0 and emailaddress1 ne null"
                  />
                  <span className="hint">Standard OData filter expression.</span>
                </label>
                <label>
                  <span>Select Fields ($select)</span>
                  <input
                    type="text"
                    value={typeof params.select === 'string' ? params.select : (params.select || []).join(',')}
                    onChange={e => handleChange('select', e.target.value)}
                    placeholder="fullname,emailaddress1,telephone1"
                  />
                  <span className="hint">Comma-separated column names to return.</span>
                </label>
                <label>
                  <span>Expand Relations ($expand)</span>
                  <input
                    type="text"
                    value={params.expand || ''}
                    onChange={e => handleChange('expand', e.target.value)}
                    placeholder="parentcustomerid_account($select=name)"
                  />
                  <span className="hint">Navigation properties to expand inline.</span>
                </label>
                <label>
                  <span>Sort Order ($orderby)</span>
                  <input
                    type="text"
                    value={params.orderby || ''}
                    onChange={e => handleChange('orderby', e.target.value)}
                    placeholder="createdon desc"
                  />
                  <span className="hint">Ordering expression.</span>
                </label>
                <label>
                  <span>Max Records ($top)</span>
                  <input
                    type="number"
                    min={1}
                    max={5000}
                    value={params.top ?? 50}
                    onChange={e => handleChange('top', Number(e.target.value))}
                  />
                </label>
              </>
            ) : (
              <label>
                <span>FetchXML Query <span className="required-badge">*</span></span>
                <textarea
                  value={params.fetch_xml ?? params.fetchXml ?? ''}
                  onChange={e => {
                    const next = { ...params, fetch_xml: e.target.value }
                    delete next.fetchXml
                    onParamsChange(next)
                  }}
                  placeholder={`<fetch top="50">\n  <entity name="contact">\n    <attribute name="fullname" />\n    <filter>\n      <condition attribute="statecode" operator="eq" value="0" />\n    </filter>\n  </entity>\n</fetch>`}
                  rows={6}
                  style={{ fontFamily: 'monospace', fontSize: 11 }}
                />
                <span className="hint">Native Dataverse FetchXML query string. Overrides OData parameters.</span>
              </label>
            )}
          </>
        )}

        {/* Search */}
        {operation === 'search' && (
          <>
            <label>
              <span>Search Term <span className="required-badge">*</span></span>
              <input
                type="text"
                value={params.query || params.search_term || params.term || ''}
                onChange={e => handleChange('query', e.target.value)}
                placeholder="Contoso or john@example.com"
              />
              <span className="hint">Keywords or email matching records across standard text columns.</span>
            </label>
            <label>
              <span>Custom OData Filter <span className="hint">(optional, overrides search term)</span></span>
              <input
                type="text"
                value={params.filter || ''}
                onChange={e => handleChange('filter', e.target.value)}
                placeholder="statecode eq 0 and companyname ne null"
              />
              <span className="hint">Use for custom tables or exact Dataverse filter expressions.</span>
            </label>
            <label>
              <span>Select Fields ($select)</span>
              <input
                type="text"
                value={typeof params.select === 'string' ? params.select : (params.select || []).join(',')}
                onChange={e => handleChange('select', e.target.value)}
                placeholder="fullname,emailaddress1,telephone1"
              />
            </label>
            <label>
              <span>Max Records ($top)</span>
              <input
                type="number"
                min={1}
                max={500}
                value={params.top ?? 50}
                onChange={e => handleChange('top', Number(e.target.value))}
              />
            </label>
          </>
        )}

        {/* Execute Action */}
        {operation === 'execute_action' && (
          <>
            <label>
              <span>Action Name <span className="required-badge">*</span></span>
              <input
                type="text"
                value={params.action_name || ''}
                onChange={e => handleChange('action_name', e.target.value)}
                placeholder="WhoAmI or custom action name"
              />
              <span className="hint">Name of the Dataverse unbound action or function.</span>
            </label>
            <label>
              <span>Action Parameters (JSON)</span>
              <textarea
                value={typeof params.payload === 'string' ? params.payload : JSON.stringify(params.payload || {}, null, 2)}
                onChange={e => {
                  try {
                    handleChange('payload', JSON.parse(e.target.value))
                  } catch {
                    handleChange('payload', e.target.value)
                  }
                }}
                placeholder='{}'
                rows={4}
                style={{ fontFamily: 'monospace', fontSize: 11 }}
              />
              <span className="hint">JSON payload sent to the action.</span>
            </label>
          </>
        )}

        {/* Pagination controls for query / search */}
        {(operation === 'query' || operation === 'search') && (
          <div className="sf-pagination" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            <label>
              <span>Records per Request (page_size)</span>
              <input
                type="number"
                min={0}
                max={5000}
                value={params.page_size ?? 0}
                onChange={e => handleChange('page_size', Number(e.target.value))}
              />
              <span className="hint">0 lets Dataverse choose (up to 5000 per page).</span>
            </label>
            <label>
              <span>Max Pages</span>
              <input
                type="number"
                min={1}
                max={100}
                value={params.max_pages ?? 10}
                onChange={e => handleChange('max_pages', Number(e.target.value))}
              />
            </label>
            <label>
              <span>Resume from nextLink (after)</span>
              <input
                type="text"
                value={params.after || ''}
                onChange={e => handleChange('after', e.target.value)}
                placeholder="{{ $json.next_link }}"
              />
              <span className="hint">Pass a previous page's next_link to continue exactly there.</span>
            </label>
            <label className="check">
              <input
                type="checkbox"
                checked={params.return_all !== false}
                onChange={e => handleChange('return_all', e.target.checked)}
              />
              Follow @odata.nextLink automatically
            </label>
          </div>
        )}
      </div>

      {/* 5. Additional Fields (Accordion matching Salesforce) */}
      {['create', 'update', 'upsert'].includes(operation) && (
        <DynamicsCrmAdditionalFields
          node={node}
          onParamsChange={onParamsChange}
          mapping={mapping}
          onPreview={onPreview}
        />
      )}

      {/* 6. Advanced Options Drawer */}
      <div className="sf-advanced" style={{ marginTop: 12 }}>
        <button
          type="button"
          className="sf-advanced-toggle"
          onClick={() => setShowAdvanced(v => !v)}
          style={{
            background: 'none',
            border: 'none',
            color: 'var(--muted)',
            fontSize: 12,
            fontWeight: 500,
            cursor: 'pointer',
            display: 'flex',
            alignItems: 'center',
            gap: 6,
            padding: '4px 0'
          }}
        >
          <span className="sf-caret">{showAdvanced ? '▾' : '▸'}</span>
          Advanced Options
        </button>

        {showAdvanced && (
          <div className="sf-advanced-body" style={{ marginTop: 8, display: 'flex', flexDirection: 'column', gap: 10 }}>
            <label>
              <span>Timeout (seconds)</span>
              <input
                type="number"
                min={1}
                max={300}
                value={params.timeout_seconds ?? 30}
                onChange={e => handleChange('timeout_seconds', Number(e.target.value))}
              />
            </label>

            {['create', 'update', 'upsert'].includes(operation) && (
              <label>
                <span>Raw Record Data (JSON)</span>
                <textarea
                  value={rawRecordJson}
                  onChange={e => handleRawRecordChange(e.target.value)}
                  placeholder='{"firstname": "John", "lastname": "Doe"}'
                  rows={4}
                  style={{ fontFamily: 'monospace', fontSize: 11 }}
                />
                <span className="hint">Bidirectionally synced with Record Fields above.</span>
              </label>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
