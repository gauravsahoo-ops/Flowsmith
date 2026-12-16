import SearchableSelect from '../SearchableSelect'

function normalizeValues(values) {
  if (Array.isArray(values)) return values
  if (typeof values === 'string') {
    return values
      .split(/[\n,]/)
      .map((value) => value.trim())
      .filter(Boolean)
  }
  return []
}

/**
 * Multi-value picker backed by the same searchable/virtualised dropdown as
 * single-value provider fields. Used for HubSpot's `property_names` list
 * (the n8n multiOptions equivalent for "Properties to return").
 */
export default function MultiValueSelect({
  values,
  onChange,
  options = [],
  placeholder = 'Add value…',
  searchPlaceholder = 'Search…',
  emptyMessage = 'No matches',
  allowCustom = false,
  customLabel = 'Use custom value',
  loading = false,
}) {
  const selected = normalizeValues(values)
  const selectedKeys = new Set(selected.map(String))
  const allOptions = Array.isArray(options) ? options : []
  const available = allOptions.filter((option) => !selectedKeys.has(String(option.value)))

  const add = (value) => {
    const key = String(value ?? '').trim()
    if (!key || selectedKeys.has(key)) return
    onChange([...selected, value])
  }

  const remove = (value) => {
    onChange(selected.filter((item) => String(item) !== String(value)))
  }

  return (
    <div className="multi-value-select" data-testid="multi-value-select">
      {selected.length > 0 && (
        <div className="multi-value-chips">
          {selected.map((value) => {
            const meta = allOptions.find((option) => String(option.value) === String(value))
            const label = meta?.label || String(value)
            return (
              <span
                key={String(value)}
                className="multi-value-chip"
                title={meta?.meta ? `${label} (${meta.meta})` : label}
              >
                {label}
                <button
                  type="button"
                  className="multi-value-chip-remove"
                  onClick={() => remove(value)}
                  aria-label={`Remove ${label}`}
                  title={`Remove ${label}`}
                >
                  ×
                </button>
              </span>
            )
          })}
        </div>
      )}
      <SearchableSelect
        value=""
        onChange={add}
        options={available}
        placeholder={placeholder}
        searchPlaceholder={searchPlaceholder}
        emptyMessage={emptyMessage}
        allowCustom={allowCustom}
        customLabel={customLabel}
        clearable={false}
        loading={loading}
        maxDropdownHeight={240}
      />
    </div>
  )
}
