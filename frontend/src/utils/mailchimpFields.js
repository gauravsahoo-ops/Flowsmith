/**
 * Pure helpers for the Mailchimp merge-field editor.
 *
 * Mailchimp audiences expose their merge fields (standard + custom) through
 * `GET /lists/{list_id}/merge-fields`. The node editor discovers them live and
 * falls back to the standard audience fields when discovery is unavailable.
 */

export const MAILCHIMP_ADDRESS_PARTS = [
  { key: 'addr1', label: 'Address line 1', placeholder: '123 Main St' },
  { key: 'addr2', label: 'Address line 2 (optional)', placeholder: 'Apt, suite, unit' },
  { key: 'city', label: 'City', placeholder: 'City' },
  { key: 'state', label: 'State / Province / Region', placeholder: 'State' },
  { key: 'zip', label: 'ZIP / Postal code', placeholder: 'Postal code' },
  { key: 'country', label: 'Country', placeholder: 'Country' },
]

export const MAILCHIMP_FALLBACK_FIELDS = [
  { name: 'FNAME', label: 'First Name', type: 'text', required: false, options: [] },
  { name: 'LNAME', label: 'Last Name', type: 'text', required: false, options: [] },
  { name: 'ADDRESS', label: 'Address', type: 'address', required: false, options: [] },
  { name: 'BIRTHDAY', label: 'Birthday', type: 'birthday', required: false, options: [] },
  { name: 'COMPANY', label: 'Company', type: 'text', required: false, options: [] },
  { name: 'PHONE', label: 'Phone Number', type: 'phone', required: false, options: [] },
]

export function normalizeMailchimpFields(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  return value
}

export function isMailchimpFieldsExpression(value) {
  return typeof value === 'string' && value.trim() !== ''
}

export function rawMailchimpFields(value) {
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
 * Valid JSON objects become editable records; in-progress JSON and
 * `{{ ... }}` expressions stay as raw text so they are never lost.
 */
export function parseMailchimpFieldsInput(text) {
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

export function mailchimpFieldOptions(fields) {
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
        meta: name,
        description,
        aliases: [name, field.label, field.type, field.description]
          .filter(Boolean)
          .map(String),
      }
    })
}

export function nextMailchimpFieldName(record = {}, fields = []) {
  const used = new Set(Object.keys(normalizeMailchimpFields(record)))
  const candidate = (Array.isArray(fields) ? fields : []).find(
    (field) => field && field.name && !used.has(String(field.name)),
  )
  if (candidate) return String(candidate.name)
  let index = 1
  while (used.has(`custom_field_${index}`)) index += 1
  return `custom_field_${index}`
}

export function renameMailchimpField(record, oldName, newName) {
  const source = normalizeMailchimpFields(record)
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

export function mailchimpFieldType(field) {
  if (!field || typeof field !== 'object') return 'text'
  return String(field.type || 'text').toLowerCase()
}

export function isMailchimpAddressField(field) {
  return mailchimpFieldType(field) === 'address'
}

export function mailchimpFieldHint(field) {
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
  if (isMailchimpAddressField(field)) {
    parts.push('Maps to Mailchimp ADDRESS fields: addr1, addr2, city, state, zip, country')
  }
  return parts.join(' · ')
}

export function mailchimpFieldPlaceholder(field, fieldName = '') {
  const type = mailchimpFieldType(field)
  if (type === 'birthday') return 'MM/DD or MM/DD/YYYY'
  if (type === 'phone') return 'Phone number or {{ expression }}'
  if (type === 'number') return 'Number or {{ expression }}'
  if (type === 'url' || type === 'imageurl') return 'https://… or {{ expression }}'
  if (type === 'date') return 'YYYY-MM-DD or {{ expression }}'
  const label = field?.label || fieldName || 'value'
  return `Value for ${label}`
}

export function normalizeMailchimpAddress(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) return {}
  return value
}

export function setMailchimpAddressPart(current, part, value) {
  const base = normalizeMailchimpAddress(current)
  const next = { ...base }
  if (value === undefined || value === null || String(value) === '') delete next[part]
  else next[part] = value
  return next
}
