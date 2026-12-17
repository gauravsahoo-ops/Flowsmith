import { useMemo, useState } from 'react'
import MappingInput from '../MappingField'
import {
  columnNumberToLetter,
  nextSheetColumnNumber,
  normalizeSheetColumns,
  parseRangeColumns,
  sheetColumnDisplayLabel,
  sortedSheetColumns,
} from '../../utils/googleSheetsColumns'
import './GoogleSheetsFields.css'

/**
 * Column/value mapping editor for Google Sheets Append Row.
 *
 * Mirrors the Salesforce Additional Fields card pattern:
 * - each mapped column is a collapsible card labelled by column number;
 * - inside, choose the column (1 = A, 2 = B, ...) and map a static or dynamic
 *   value with the upstream field picker;
 * - legacy `values` arrays are shown as Column 1..N cards and converted to the
 *   column map the first time the user edits them.
 */
export default function GoogleSheetsFields({
  value,
  legacyValues = [],
  range = '',
  onChange,
  mapping = [],
  onPreview,
  required = false,
  error = null,
  defaultExpanded = false,
}) {
  const [expanded, setExpanded] = useState(() => {
    if (!defaultExpanded) return {}
    const initial = {}
    for (const key of Object.keys(normalizeSheetColumns(value, legacyValues))) {
      initial[key] = true
    }
    return initial
  })

  const columns = useMemo(
    () => normalizeSheetColumns(value, legacyValues),
    [value, legacyValues],
  )
  const entries = useMemo(() => sortedSheetColumns(columns), [columns])
  const rangeColumns = useMemo(() => parseRangeColumns(range), [range])

  const highestExisting = entries.length > 0 ? entries[entries.length - 1].column : 0
  const rangeStart = rangeColumns?.start || 1
  const maxColumn = Math.max(rangeColumns?.end || 26, highestExisting || 0, 1)
  const usedColumns = new Set(entries.map((entry) => entry.column))

  const toggleColumn = (key) => {
    setExpanded((prev) => ({ ...prev, [key]: !prev[key] }))
  }

  const toggleAll = (collapse) => {
    if (collapse) {
      setExpanded({})
      return
    }
    const next = {}
    for (const entry of entries) next[entry.key] = true
    setExpanded(next)
  }

  const allCollapsed =
    entries.length > 0 && entries.every((entry) => !expanded[entry.key])

  const addColumn = () => {
    const nextNumber = nextSheetColumnNumber(columns)
    const key = String(nextNumber)
    onChange({ ...columns, [key]: '' })
    setExpanded((prev) => ({ ...prev, [key]: true }))
  }

  const removeColumn = (key, event) => {
    if (event) event.stopPropagation()
    const next = { ...columns }
    delete next[key]
    onChange(next)
    setExpanded((prev) => {
      if (!(key in prev)) return prev
      const copy = { ...prev }
      delete copy[key]
      return copy
    })
  }

  const renameColumn = (oldKey, nextNumber) => {
    const oldNumber = Number(oldKey)
    const target = Number(nextNumber)
    if (!target || target === oldNumber) return
    const targetKey = String(target)
    if (Object.prototype.hasOwnProperty.call(columns, targetKey)) return
    const next = { ...columns }
    const mappedValue = next[String(oldNumber)]
    delete next[String(oldNumber)]
    next[targetKey] = mappedValue ?? ''
    onChange(next)
    setExpanded((prev) => {
      if (!(String(oldNumber) in prev)) return prev
      const copy = { ...prev }
      const wasOpen = copy[String(oldNumber)]
      delete copy[String(oldNumber)]
      if (wasOpen) copy[targetKey] = true
      return copy
    })
  }

  const setColumnValue = (key, nextValue) => {
    onChange({ ...columns, [key]: nextValue ?? '' })
  }

  return (
    <div className="gs-fields" data-testid="gs-fields-editor">
      <div className="gs-fields-head">
        <h4>
          Columns and values
          {entries.length > 0 && (
            <span className="gs-fields-count">({entries.length})</span>
          )}
          {required && <span className="dncp-required-mark">*</span>}
        </h4>
        <div className="gs-fields-line" />
        {entries.length > 0 && (
          <div className="gs-fields-actions">
            <button
              type="button"
              className="ghost small"
              onClick={() => toggleAll(!allCollapsed)}
              title={allCollapsed ? 'Expand all columns' : 'Collapse all columns'}
            >
              {allCollapsed ? 'Expand all' : 'Collapse all'}
            </button>
          </div>
        )}
      </div>

      <span className="dncp-field-hint gs-fields-intro">
        Map spreadsheet column numbers (1 = A, 2 = B, …) to static values or
        dynamic expressions.
      </span>

      {entries.length === 0 && (
        <p className="dncp-field-hint gs-fields-empty">
          No columns mapped yet. Add a column to map a value into the appended row.
        </p>
      )}

      <div className="gs-fields-list">
        {entries.map((entry) => {
          const key = entry.key
          const column = entry.column
          const isOpen = Boolean(expanded[key])
          const optionNumbers = new Set()
          for (let n = rangeStart; n <= maxColumn; n += 1) {
            if (n === column || !usedColumns.has(n)) optionNumbers.add(n)
          }
          if (column && !optionNumbers.has(column)) optionNumbers.add(column)
          const options = [...optionNumbers].sort((a, b) => a - b)
          return (
            <div
              key={key}
              className={`gs-field ${isOpen ? 'is-open' : 'is-collapsed'}`}
              data-testid={`gs-column-${key}`}
            >
              <div className="gs-field-head">
                <button
                  type="button"
                  className="gs-field-toggle"
                  onClick={() => toggleColumn(key)}
                  aria-expanded={isOpen}
                  title={isOpen ? 'Click to collapse' : 'Click to expand'}
                >
                  <span className={`gs-field-arrow ${isOpen ? 'open' : ''}`}>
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
                  <span className="gs-field-title">Column {column}</span>
                  <span className="gs-field-meta">{columnNumberToLetter(column)}</span>
                </button>
                <button
                  type="button"
                  className="ghost small gs-field-remove"
                  onClick={(event) => removeColumn(key, event)}
                  aria-label={`Remove column ${column}`}
                  title="Remove column"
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
                <div className="gs-field-body">
                  <label className="gs-field-control">
                    <span className="gs-field-control-label">Column</span>
                    <select
                      className="dncp-input"
                      value={column}
                      onChange={(event) => renameColumn(key, event.target.value)}
                      aria-label={`Column selector for column ${column}`}
                    >
                      {options.map((option) => (
                        <option key={option} value={option}>
                          {sheetColumnDisplayLabel(option)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <div className="gs-field-control">
                    <span className="gs-field-control-label">Value</span>
                    <MappingInput
                      schema={{
                        title: '',
                        placeholder: 'Static value or {{ $json.field }}',
                      }}
                      value={entry.value ?? ''}
                      onChange={(next) => setColumnValue(key, next)}
                      path={`columns.${key}`}
                      mapping={mapping}
                      onPreview={onPreview}
                      showLabel={false}
                    />
                  </div>
                </div>
              )}
            </div>
          )
        })}
      </div>

      <button
        type="button"
        className="ghost gs-add-column"
        onClick={addColumn}
        data-testid="gs-add-column"
      >
        + Add Column
      </button>

      {error && (
        <span
          className="dncp-field-error"
          role="alert"
          data-testid="dncp-error-columns"
        >
          {error}
        </span>
      )}
    </div>
  )
}
