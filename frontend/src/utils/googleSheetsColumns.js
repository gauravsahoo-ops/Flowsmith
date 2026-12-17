/**
 * Pure helpers for the Google Sheets column/value mapping UI.
 *
 * Append payloads use a column-number keyed map:
 *   {"1": "{{ $json.name }}", "3": "static value"}
 * where column 1 = A, 2 = B, ... (1-based spreadsheet columns).
 * Legacy workflows stored a row array under `values`; those are converted
 * to the same map for display while editing.
 */

const COLUMN_LETTER_RE = /^\$?([A-Za-z]{1,3})$/
const A1_RANGE_RE = /^\$?([A-Za-z]{1,3})(?:\$?\d+)?(?::\$?([A-Za-z]{1,3})(?:\$?\d+)?)?$/

export function columnNumberToLetter(number) {
  let n = Number(number)
  if (!Number.isInteger(n) || n < 1) return ''
  let out = ''
  while (n > 0) {
    n -= 1
    out = String.fromCharCode(65 + (n % 26)) + out
    n = Math.floor(n / 26)
  }
  return out
}

export function columnKeyToNumber(key) {
  if (typeof key === 'number') {
    return Number.isInteger(key) && key > 0 ? key : null
  }
  const raw = String(key ?? '').trim()
  if (!raw) return null
  if (/^\d+$/.test(raw)) {
    const n = Number(raw)
    return n > 0 ? n : null
  }
  const match = raw.match(COLUMN_LETTER_RE)
  if (!match) return null
  let n = 0
  for (const ch of match[1].toUpperCase()) {
    n = n * 26 + (ch.charCodeAt(0) - 64)
  }
  return n
}

export function parseRangeColumns(range) {
  const raw = String(range ?? '').trim()
  if (!raw) return null
  const ref = raw.includes('!') ? raw.slice(raw.lastIndexOf('!') + 1).trim() : raw
  const match = ref.match(A1_RANGE_RE)
  if (!match) return null
  const start = columnKeyToNumber(match[1])
  const end = match[2] ? columnKeyToNumber(match[2]) : start
  if (!start || !end || end < start) return null
  return { start, end }
}

export function normalizeSheetColumns(value, legacyValues = []) {
  let source = value
  const isEmptyObject =
    !value ||
    typeof value !== 'object' ||
    Array.isArray(value) ||
    Object.keys(value).length === 0
  if (isEmptyObject && Array.isArray(legacyValues) && legacyValues.length > 0) {
    source = legacyValues
  }
  if (Array.isArray(source)) {
    const out = {}
    source.forEach((val, index) => {
      out[String(index + 1)] = val ?? ''
    })
    return out
  }
  if (source && typeof source === 'object') {
    const out = {}
    for (const [key, val] of Object.entries(source)) {
      const number = columnKeyToNumber(key)
      if (number) out[String(number)] = val ?? ''
    }
    return out
  }
  return {}
}

export function sortedSheetColumns(columns = {}) {
  return Object.entries(columns)
    .map(([key, value]) => ({
      key: String(columnKeyToNumber(key) ?? key),
      column: columnKeyToNumber(key),
      value,
    }))
    .filter((entry) => entry.column)
    .sort((a, b) => a.column - b.column)
}

export function nextSheetColumnNumber(columns = {}) {
  const numbers = Object.keys(columns)
    .map((key) => columnKeyToNumber(key))
    .filter(Boolean)
  return numbers.length > 0 ? Math.max(...numbers) + 1 : 1
}

export function sheetColumnDisplayLabel(number) {
  return `Column ${number} (${columnNumberToLetter(number)})`
}
