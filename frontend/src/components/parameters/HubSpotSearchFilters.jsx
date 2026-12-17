import { useEffect, useMemo, useState } from 'react'
import SearchableSelect from '../SearchableSelect'
import MappingInput from '../MappingField'
import { api } from '../../api'
import './HubSpotFields.css'

export const HUBSPOT_SEARCH_OPERATORS = [
  { value: 'EQ', label: 'Equal' },
  { value: 'NEQ', label: 'Not equal' },
  { value: 'CONTAINS_TOKEN', label: 'Contains token' },
  { value: 'NOT_CONTAINS_TOKEN', label: 'Does not contain token' },
  { value: 'LT', label: 'Less than' },
  { value: 'LTE', label: 'Less than or equal' },
  { value: 'GT', label: 'Greater than' },
  { value: 'GTE', label: 'Greater than or equal' },
  { value: 'HAS_PROPERTY', label: 'Is known' },
  { value: 'NOT_HAS_PROPERTY', label: 'Is unknown' },
  { value: 'IN', label: 'In list' },
  { value: 'NOT_IN', label: 'Not in list' },
]

function emptyGroup() {
  return { filters: [{ property_name: '', operator: 'EQ', value: '' }] }
}

/**
 * Visual filter-group editor for HubSpot Search.
 *
 * Mirrors HubSpot's search filter groups: filters inside a group are ANDed,
 * groups are ORed together. Property options come from live CRM property
 * discovery for the chosen object type.
 */
export default function HubSpotSearchFilters({
  value,
  onChange,
  objectName = '',
  credentialId = '',
  mapping = [],
  onPreview = null,
  error = null,
}) {
  const groups = useMemo(() => {
    if (!Array.isArray(value)) return []
    return value
      .filter((group) => group && typeof group === 'object')
      .map((group) => ({
        filters: Array.isArray(group.filters)
          ? group.filters.filter((f) => f && typeof f === 'object')
          : [],
      }))
  }, [value])

  const [fields, setFields] = useState([])
  const [loadingFields, setLoadingFields] = useState(false)

  useEffect(() => {
    if (!objectName) {
      setFields([])
      return undefined
    }
    let active = true
    setLoadingFields(true)
    api
      .connectorObjectFields('hubspot', objectName, credentialId || '')
      .then((result) => {
        if (!active) return
        const list = Array.isArray(result?.fields)
          ? result.fields
          : Array.isArray(result?.data?.fields)
            ? result.data.fields
            : []
        setFields(list)
      })
      .catch(() => {
        if (active) setFields([])
      })
      .finally(() => {
        if (active) setLoadingFields(false)
      })
    return () => {
      active = false
    }
  }, [objectName, credentialId])

  const propertyOptions = useMemo(
    () =>
      fields
        .filter((field) => field?.name)
        .map((field) => ({
          label: field.label && field.label !== field.name ? `${field.label} (${field.name})` : field.name,
          value: field.name,
        })),
    [fields],
  )

  const setGroups = (nextGroups) => onChange(nextGroups)

  const addGroup = () => setGroups([...groups, emptyGroup()])

  const removeGroup = (groupIndex) => {
    setGroups(groups.filter((_, index) => index !== groupIndex))
  }

  const addFilter = (groupIndex) => {
    const next = groups.map((group, index) =>
      index === groupIndex
        ? { ...group, filters: [...group.filters, { property_name: '', operator: 'EQ', value: '' }] }
        : group,
    )
    setGroups(next)
  }

  const updateFilter = (groupIndex, filterIndex, patch) => {
    const next = groups.map((group, gi) =>
      gi === groupIndex
        ? {
            ...group,
            filters: group.filters.map((filter, fi) =>
              fi === filterIndex ? { ...filter, ...patch } : filter,
            ),
          }
        : group,
    )
    setGroups(next)
  }

  const removeFilter = (groupIndex, filterIndex) => {
    const next = groups.map((group, gi) =>
      gi === groupIndex
        ? { ...group, filters: group.filters.filter((_, fi) => fi !== filterIndex) }
        : group,
    )
    setGroups(next)
  }

  return (
    <div className="hs-search-filters" data-testid="hs-search-filters-editor">
      <span className="dncp-field-hint">
        Filters in the same group are ANDed; groups are ORed together. Leave
        Filter groups empty to use the simple Search property / Search value pair.
      </span>
      {loadingFields && <span className="dncp-field-hint">Loading {objectName} properties.</span>}

      {groups.map((group, groupIndex) => (
        <div className="hs-filter-group" key={groupIndex} data-testid={`hs-filter-group-${groupIndex}`}>
          <div className="hs-filter-group-head">
            <span>Filter group {groupIndex + 1} (OR)</span>
            <button
              type="button"
              className="hs-filter-remove"
              onClick={() => removeGroup(groupIndex)}
              aria-label={`Remove filter group ${groupIndex + 1}`}
              title="Remove filter group"
            >
              <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <line x1="18" y1="6" x2="6" y2="18" />
                <line x1="6" y1="6" x2="18" y2="18" />
              </svg>
            </button>
          </div>

          {group.filters.map((filter, filterIndex) => {
            const operator = String(filter.operator || 'EQ').toUpperCase()
            const hasValue = operator !== 'HAS_PROPERTY' && operator !== 'NOT_HAS_PROPERTY'
            return (
              <div className="hs-filter-row" key={filterIndex} data-testid={`hs-filter-${groupIndex}-${filterIndex}`}>
                <div className="hs-filter-control">
                  <span className="hs-filter-control-label">Property</span>
                  <SearchableSelect
                    value={filter.property_name || ''}
                    onChange={(next) => updateFilter(groupIndex, filterIndex, { property_name: next || '' })}
                    options={propertyOptions}
                    placeholder="Select property."
                    searchPlaceholder="Search HubSpot properties."
                    emptyMessage="No properties match. Type a custom property API name."
                    allowCustom
                    customLabel="Use property"
                    clearable
                    loading={loadingFields}
                    maxDropdownHeight={240}
                  />
                </div>
                <div className="hs-filter-control" style={{ flex: '0 1 150px' }}>
                  <span className="hs-filter-control-label">Operator</span>
                  <select
                    className="dncp-input"
                    value={operator}
                    onChange={(event) =>
                      updateFilter(groupIndex, filterIndex, { operator: event.target.value })
                    }
                    aria-label="Filter operator"
                  >
                    {HUBSPOT_SEARCH_OPERATORS.map((option) => (
                      <option key={option.value} value={option.value}>
                        {option.label}
                      </option>
                    ))}
                  </select>
                </div>
                {hasValue && (
                  <div className="hs-filter-control">
                    <span className="hs-filter-control-label">Value</span>
                    <MappingInput
                      schema={{
                        title: '',
                        placeholder: 'Static value or {{ $json.field }}',
                      }}
                      value={filter.value ?? ''}
                      onChange={(next) => updateFilter(groupIndex, filterIndex, { value: next ?? '' })}
                      path={`filter_groups.${groupIndex}.filters.${filterIndex}.value`}
                      mapping={mapping}
                      onPreview={onPreview}
                      showLabel={false}
                    />
                  </div>
                )}
                <button
                  type="button"
                  className="hs-filter-remove"
                  onClick={() => removeFilter(groupIndex, filterIndex)}
                  aria-label={`Remove filter ${filterIndex + 1}`}
                  title="Remove filter"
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
            onClick={() => addFilter(groupIndex)}
            data-testid={`hs-add-filter-${groupIndex}`}
            style={{ alignSelf: 'flex-start' }}
          >
            + Add Filter
          </button>
        </div>
      ))}

      <button
        type="button"
        className="ghost small"
        onClick={addGroup}
        data-testid="hs-add-filter-group"
        style={{ alignSelf: 'flex-start' }}
      >
        + Add Filter Group
      </button>

      {error && (
        <span className="dncp-field-error" role="alert" data-testid="dncp-error-filter_groups">
          {error}
        </span>
      )}
    </div>
  )
}
