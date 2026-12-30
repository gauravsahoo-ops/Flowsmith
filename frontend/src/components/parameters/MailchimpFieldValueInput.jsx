import MappingInput from '../MappingField'
import {
  MAILCHIMP_ADDRESS_PARTS,
  isMailchimpAddressField,
  mailchimpFieldPlaceholder,
  normalizeMailchimpAddress,
  setMailchimpAddressPart,
} from '../../utils/mailchimpFields'

/**
 * Value editor for one Mailchimp merge field.
 *
 * Every field accepts upstream `{{ ... }}` expressions through MappingField.
 * Mailchimp's structured ADDRESS merge field is expanded into its six
 * `addr1/addr2/city/state/zip/country` subfields, matching the object shape
 * Mailchimp's API expects.
 */
export default function MailchimpFieldValueInput({
  field,
  fieldName,
  value,
  onChange,
  mapping = [],
  onPreview,
}) {
  if (isMailchimpAddressField(field)) {
    if (typeof value === 'string' && value.trim() !== '') {
      return (
        <div className="mc-address-expression" data-testid={`mc-address-expression-${fieldName}`}>
          <MappingInput
            schema={{
              title: '',
              placeholder: 'Address object or {{ expression }}',
              type: 'object',
            }}
            value={value}
            onChange={onChange}
            path={`merge_fields.${fieldName}`}
            mapping={mapping}
            onPreview={onPreview}
            showLabel={false}
          />
          <button
            type="button"
            className="ghost small"
            onClick={() => onChange({})}
            title="Replace the address expression with structured address fields"
          >
            Use address fields
          </button>
        </div>
      )
    }
    const address = normalizeMailchimpAddress(value)
    return (
      <div className="mc-address-grid" data-testid={`mc-address-grid-${fieldName}`}>
        {MAILCHIMP_ADDRESS_PARTS.map((part) => (
          <label key={part.key} className="mc-address-part">
            <span>{part.label}</span>
            <MappingInput
              schema={{ title: '', placeholder: part.placeholder, type: 'string' }}
              value={address[part.key] ?? ''}
              onChange={(next) => onChange(setMailchimpAddressPart(address, part.key, next))}
              path={`merge_fields.${fieldName}.${part.key}`}
              mapping={mapping}
              onPreview={onPreview}
              showLabel={false}
            />
          </label>
        ))}
      </div>
    )
  }

  return (
    <MappingInput
      schema={{
        title: '',
        placeholder: mailchimpFieldPlaceholder(field, fieldName),
        type: field?.type,
      }}
      value={value ?? ''}
      onChange={onChange}
      path={`merge_fields.${fieldName}`}
      mapping={mapping}
      onPreview={onPreview}
      showLabel={false}
    />
  )
}
