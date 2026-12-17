/**
 * Pure helpers for the HubSpot field mapping UI.
 *
 * HubSpot's property metadata is fetched live from the connector, matching
 * n8n's `/crm/v3/properties/{objectType}` discovery approach. These helpers
 * keep the rendering component small and make the value transforms testable.
 */

export const EMPTY_HUBSPOT_FIELDS = []

export const HUBSPOT_FALLBACK_FIELDS = {
  contacts: [
    { name: 'email', label: 'Email', type: 'string' },
    { name: 'firstname', label: 'First Name', type: 'string' },
    { name: 'lastname', label: 'Last Name', type: 'string' },
    { name: 'phone', label: 'Phone', type: 'string' },
    { name: 'company', label: 'Company', type: 'string' },
    { name: 'jobtitle', label: 'Job Title', type: 'string' },
    { name: 'lifecyclestage', label: 'Lifecycle Stage', type: 'enumeration' },
    { name: 'hs_lead_status', label: 'Lead Status', type: 'enumeration' },
  ],
  companies: [
    { name: 'name', label: 'Name', type: 'string' },
    { name: 'domain', label: 'Domain', type: 'string' },
    { name: 'industry', label: 'Industry', type: 'enumeration' },
    { name: 'phone', label: 'Phone', type: 'string' },
    { name: 'city', label: 'City', type: 'string' },
    { name: 'state', label: 'State/Region', type: 'string' },
    { name: 'country', label: 'Country/Region', type: 'string' },
    { name: 'description', label: 'Description', type: 'string' },
  ],
  deals: [
    { name: 'dealname', label: 'Deal Name', type: 'string' },
    { name: 'pipeline', label: 'Pipeline', type: 'enumeration' },
    { name: 'dealstage', label: 'Deal Stage', type: 'enumeration' },
    { name: 'amount', label: 'Amount', type: 'number' },
    { name: 'closedate', label: 'Close Date', type: 'date' },
  ],
  tickets: [
    { name: 'subject', label: 'Subject', type: 'string' },
    { name: 'content', label: 'Description', type: 'string' },
    { name: 'hs_ticket_priority', label: 'Priority', type: 'enumeration' },
    { name: 'hs_pipeline', label: 'Pipeline', type: 'enumeration' },
    { name: 'hs_pipeline_stage', label: 'Ticket Status', type: 'enumeration' },
  ],
  products: [
    { name: 'name', label: 'Name', type: 'string' },
    { name: 'description', label: 'Description', type: 'string' },
    { name: 'price', label: 'Price', type: 'number' },
    { name: 'sku', label: 'SKU', type: 'string' },
  ],
  quotes: [
    { name: 'hs_title', label: 'Title', type: 'string' },
    { name: 'hs_expiration_date', label: 'Expiration Date', type: 'date' },
    { name: 'hs_status', label: 'Status', type: 'enumeration' },
  ],
}

export function normalizeHubSpotProperties(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  return value
}

export function isHubSpotPropertiesExpression(value) {
  return typeof value === 'string' && value.trim() !== ''
}

export function rawHubSpotProperties(value) {
  if (value === undefined || value === null) return ''
  if (typeof value === 'string') return value
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value, null, 2)
    } catch {
      return ''
    }
  }
  return String(value)
}

/**
 * Raw editor values parse to an object when they are valid JSON objects;
 * everything else (in-progress JSON or `{{ ... }}` expressions) stays text.
 */
export function parseHubSpotPropertiesInput(text) {
  const raw = String(text ?? '')
  const trimmed = raw.trim()
  if (!trimmed) return {}
  try {
    const parsed = JSON.parse(trimmed)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) return parsed
  } catch {
    // Expressions and partially typed JSON are allowed in the raw editor.
  }
  return raw
}

export function hubSpotFieldOptions(fields) {
  return (Array.isArray(fields) ? fields : [])
    .filter((field) => field && typeof field === 'object' && field.name)
    .map((field) => {
      const name = String(field.name)
      const label = field.label && field.label !== name ? String(field.label) : name
      const description = [
        field.type,
        field.required ? 'required' : '',
        field.description,
      ]
        .filter(Boolean)
        .join(' · ')
      return {
        value: name,
        label,
        meta: label !== name ? name : (field.type || ''),
        description,
        aliases: [name, field.label, field.type, field.description]
          .filter(Boolean)
          .map(String),
      }
    })
}

export function nextHubSpotFieldName(record = {}, fields = []) {
  const used = new Set(Object.keys(normalizeHubSpotProperties(record)))
  const candidate = (Array.isArray(fields) ? fields : []).find(
    (field) => field && field.name && !used.has(String(field.name)),
  )
  if (candidate) return String(candidate.name)
  let index = 1
  while (used.has(`custom_property_${index}`)) index += 1
  return `custom_property_${index}`
}

export function renameHubSpotProperty(record, oldName, newName) {
  const source = normalizeHubSpotProperties(record)
  const target = String(newName ?? '').trim()
  if (!target || target === oldName) return { ok: true, record: source }
  if (Object.prototype.hasOwnProperty.call(source, target)) {
    return { ok: false, error: `"${target}" is already mapped.`, record: source }
  }
  const next = {}
  for (const [key, value] of Object.entries(source)) {
    if (key === oldName) next[target] = value
    else next[key] = value
  }
  return { ok: true, record: next }
}

export function hubSpotFieldHint(field) {
  if (!field || typeof field !== 'object') return ''
  const parts = []
  if (field.type) parts.push(`Type: ${field.type}`)
  if (Array.isArray(field.options) && field.options.length > 0) {
    const values = field.options
      .map((option) => (option && typeof option === 'object' ? option.value ?? option.label : option))
      .filter((value) => value !== undefined && value !== null && value !== '')
      .slice(0, 8)
      .map(String)
    if (values.length > 0) {
      parts.push(`Allowed: ${values.join(', ')}${field.options.length > 8 ? '…' : ''}`)
    }
  }
  if (field.description) parts.push(String(field.description))
  return parts.join(' · ')
}

export function hubSpotFieldOptionsList(field) {
  if (!field || !Array.isArray(field.options)) return []
  return field.options
    .filter((option) => option && typeof option === 'object' && option.value !== undefined && option.value !== null && option.value !== '')
    .map((option) => ({
      label: option.label !== undefined && option.label !== null && option.label !== '' ? String(option.label) : String(option.value),
      value: String(option.value),
    }))
}

export function hubSpotFieldControlKind(field) {
  if (!field || typeof field !== 'object') return 'text'
  const type = String(field.type || '').toLowerCase()
  const options = hubSpotFieldOptionsList(field)
  if (type === 'enumeration' || type === 'select' || type === 'radio') {
    return options.length > 0 ? 'select' : 'text'
  }
  if (type === 'bool' || type === 'boolean' || type === 'checkbox') return 'boolean'
  if (['number', 'integer', 'decimal', 'currency', 'percent'].includes(type)) return 'number'
  if (type === 'date') return 'date'
  if (type === 'datetime' || type === 'date_time') return 'datetime'
  if (type === 'object_coordinates') return 'text'
  return options.length > 0 ? 'select' : 'text'
}

export function hubSpotDateInputValue(value) {
  if (value === undefined || value === null) return ''
  const text = String(value).trim()
  if (!text) return ''
  const match = text.match(/^\d{4}-\d{2}-\d{2}/)
  if (match) return match[0]
  const parsed = Date.parse(text)
  if (!Number.isNaN(parsed)) return new Date(parsed).toISOString().slice(0, 10)
  return ''
}

function localDateTimeValue(date) {
  const pad = (part) => String(part).padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`
}

export function hubSpotDateTimeInputValue(value) {
  if (value === undefined || value === null) return ''
  const text = String(value).trim()
  if (!text) return ''
  if (/^\d{10,16}$/.test(text)) {
    const numeric = Number(text)
    const date = new Date(numeric < 1e12 ? numeric * 1000 : numeric)
    return Number.isNaN(date.getTime()) ? '' : localDateTimeValue(date)
  }
  const parsed = Date.parse(text)
  if (!Number.isNaN(parsed)) return localDateTimeValue(new Date(parsed))
  const match = text.match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})/)
  return match ? match[1] : ''
}

export function hubSpotDateTimeOutputValue(value) {
  if (!value) return ''
  const date = new Date(String(value))
  return Number.isNaN(date.getTime()) ? String(value) : date.toISOString()
}
