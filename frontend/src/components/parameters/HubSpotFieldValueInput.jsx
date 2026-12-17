import { useState } from 'react'
import MappingInput from '../MappingField'
import {
  hubSpotDateInputValue,
  hubSpotDateTimeInputValue,
  hubSpotDateTimeOutputValue,
  hubSpotFieldControlKind,
  hubSpotFieldOptionsList,
} from '../../utils/hubspotFields'

function asString(value) {
  if (value === undefined || value === null) return ''
  if (typeof value === 'object') {
    try {
      return JSON.stringify(value)
    } catch {
      return ''
    }
  }
  return String(value)
}

function kindLabel(kind) {
  return {
    select: 'select',
    boolean: 'toggle',
    number: 'number input',
    date: 'date picker',
    datetime: 'date-time picker',
  }[kind] || 'field control'
}

/**
 * Type-aware HubSpot property value editor (n8n-inspired).
 *
 * Enumeration, boolean, number, date and datetime properties get dedicated
 * controls, while any value can switch to an upstream expression / mapping
 * input. Existing `{{ ... }}` expressions stay in expression mode so they are
 * never mangled by a typed control.
 */
export default function HubSpotFieldValueInput({
  field,
  fieldName,
  value,
  onChange,
  mapping = [],
  onPreview,
}) {
  const kind = hubSpotFieldControlKind(field)
  const [expressionMode, setExpressionMode] = useState(false)
  const textValue = asString(value)
  const hasExpression = textValue.includes('{{') && textValue.includes('}}')

  if (kind === 'text') {
    return (
      <MappingInput
        schema={{ title: '', placeholder: field?.description || `Value for ${field?.label || fieldName}`, type: field?.type }}
        value={value ?? ''}
        onChange={onChange}
        path={`properties.${fieldName}`}
        mapping={mapping}
        onPreview={onPreview}
        showLabel={false}
      />
    )
  }

  const expressionHeading = (
    <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
      <div className="hs-typed-control">
        <MappingInput
          schema={{ title: '', placeholder: `Value or expression for ${field?.label || fieldName}`, type: field?.type }}
          value={value ?? ''}
          onChange={onChange}
          path={`properties.${fieldName}`}
          mapping={mapping}
          onPreview={onPreview}
          showLabel={false}
        />
      </div>
      <button
        type="button"
        className="fx-btn hs-typed-toggle"
        onClick={() => {
          onChange('')
          setExpressionMode(false)
        }}
        title={`Clear expression and use ${kindLabel(kind)}`}
      >
        Use control
      </button>
    </div>
  )

  if (expressionMode || hasExpression) return expressionHeading

  const options = hubSpotFieldOptionsList(field)
  const switchToExpression = () => setExpressionMode(true)

  if (kind === 'select') {
    const known = options.some((option) => option.value === textValue)
    return (
      <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
        <div className="hs-typed-control">
          <select
            id={`dncp-hs-typed-${fieldName}`}
            className="dncp-input"
            value={textValue}
            onChange={(event) => onChange(event.target.value)}
          >
            <option value="">Select an option…</option>
            {textValue && !known && <option value={textValue}>{textValue}</option>}
            {options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </div>
        <button type="button" className="fx-btn hs-typed-toggle" onClick={switchToExpression} title="Use an expression">fx</button>
      </div>
    )
  }

  if (kind === 'boolean') {
    const yes = options.find((option) => option.value === 'true')?.label || 'Yes'
    const no = options.find((option) => option.value === 'false')?.label || 'No'
    const checked = textValue === 'true'
    return (
      <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
        <div className="hs-typed-control">
          <label className="hs-typed-checkbox">
            <input
              type="checkbox"
              checked={checked}
              onChange={(event) => onChange(event.target.checked ? 'true' : 'false')}
            />
            <span>{textValue === '' ? `Not set (${no})` : checked ? yes : no}</span>
          </label>
        </div>
        <button type="button" className="fx-btn hs-typed-toggle" onClick={switchToExpression} title="Use an expression">fx</button>
      </div>
    )
  }

  if (kind === 'number') {
    return (
      <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
        <div className="hs-typed-control">
          <input
            id={`dncp-hs-typed-${fieldName}`}
            type="number"
            step="any"
            className="dncp-input"
            value={textValue}
            onChange={(event) => onChange(event.target.value)}
            placeholder={`Number for ${field?.label || fieldName}`}
          />
        </div>
        <button type="button" className="fx-btn hs-typed-toggle" onClick={switchToExpression} title="Use an expression">fx</button>
      </div>
    )
  }

  if (kind === 'date') {
    return (
      <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
        <div className="hs-typed-control">
          <input
            id={`dncp-hs-typed-${fieldName}`}
            type="date"
            className="dncp-input"
            value={hubSpotDateInputValue(textValue)}
            onChange={(event) => onChange(event.target.value)}
          />
        </div>
        <button type="button" className="fx-btn hs-typed-toggle" onClick={switchToExpression} title="Use an expression">fx</button>
      </div>
    )
  }

  return (
    <div className="hs-typed-value" data-testid={`hs-typed-${fieldName}`}>
      <div className="hs-typed-control">
        <input
          id={`dncp-hs-typed-${fieldName}`}
          type="datetime-local"
          className="dncp-input"
          value={hubSpotDateTimeInputValue(textValue)}
          onChange={(event) => onChange(hubSpotDateTimeOutputValue(event.target.value))}
        />
      </div>
      <button type="button" className="fx-btn hs-typed-toggle" onClick={switchToExpression} title="Use an expression">fx</button>
    </div>
  )
}
