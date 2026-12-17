import MappingInput from '../MappingField'
import './GoogleSheetsFields.css'

/**
 * Row filter editor for Google Sheets Read Rows.
 *
 * Each filter compares a sheet column (header name from row 1, column letter,
 * or 1-based number) against a static value or upstream expression.
 */
export default function GoogleSheetsFilters({
  value,
  onChange,
  mapping = [],
  onPreview = null,
  error = null,
}) {
  const rows = Array.isArray(value)
    ? value.filter((entry) => entry && typeof entry === 'object')
    : []

  const addFilter = () => {
    onChange([...rows, { column: '', value: '' }])
  }

  const updateFilter = (index, patch) => {
    onChange(rows.map((row, i) => (i === index ? { ...row, ...patch } : row)))
  }

  const removeFilter = (index) => {
    onChange(rows.filter((_, i) => i !== index))
  }

  return (
    <div className="gs-filters" data-testid="gs-filters-editor">
      <div className="gs-fields-head">
        <h4>Row filters</h4>
        <div className="gs-fields-line" />
      </div>
      <span className="dncp-field-hint gs-fields-intro">
        Match rows where a column equals a value. Use the header name from row 1
        (e.g. Status), a column letter (B), or a 1-based number (2).
      </span>

      {rows.length === 0 && (
        <p className="dncp-field-hint gs-fields-empty">
          No filters yet. All rows in the range are returned.
        </p>
      )}

      <div className="gs-filters-list">
        {rows.map((row, index) => (
          <div className="gs-filter-row" key={index} data-testid={`gs-filter-${index}`}>
            <label className="gs-filter-control">
              <span className="gs-field-control-label">Column</span>
              <input
                className="dncp-input"
                value={row.column ?? ''}
                onChange={(event) => updateFilter(index, { column: event.target.value })}
                placeholder="Header name, A, or 1"
                aria-label={`Filter ${index + 1} column`}
              />
            </label>
            <div className="gs-filter-control">
              <span className="gs-field-control-label">Value</span>
              <MappingInput
                schema={{
                  title: '',
                  placeholder: 'Static value or {{ $json.field }}',
                }}
                value={row.value ?? ''}
                onChange={(next) => updateFilter(index, { value: next ?? '' })}
                path={`filters.${index}.value`}
                mapping={mapping}
                onPreview={onPreview}
                showLabel={false}
              />
            </div>
            <button
              type="button"
              className="ghost small gs-field-remove"
              onClick={() => removeFilter(index)}
              aria-label={`Remove filter ${index + 1}`}
              title="Remove filter"
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>
        ))}
      </div>

      <button
        type="button"
        className="ghost gs-add-column"
        onClick={addFilter}
        data-testid="gs-add-filter"
      >
        + Add Filter
      </button>

      {error && (
        <span className="dncp-field-error" role="alert" data-testid="dncp-error-filters">
          {error}
        </span>
      )}
    </div>
  )
}
