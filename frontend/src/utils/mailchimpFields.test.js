import { describe, it, expect } from 'vitest'
import {
  MAILCHIMP_ADDRESS_PARTS,
  MAILCHIMP_FALLBACK_FIELDS,
  isMailchimpAddressField,
  mailchimpFieldHint,
  mailchimpFieldOptions,
  mailchimpFieldPlaceholder,
  nextMailchimpFieldName,
  normalizeMailchimpAddress,
  parseMailchimpFieldsInput,
  rawMailchimpFields,
  renameMailchimpField,
  setMailchimpAddressPart,
} from './mailchimpFields'

describe('mailchimpFields utils', () => {
  it('exposes the standard audience fields as fallback options', () => {
    expect(MAILCHIMP_FALLBACK_FIELDS.map((field) => field.name)).toEqual([
      'FNAME',
      'LNAME',
      'ADDRESS',
      'BIRTHDAY',
      'COMPANY',
      'PHONE',
    ])
    const options = mailchimpFieldOptions(MAILCHIMP_FALLBACK_FIELDS)
    expect(options[0]).toMatchObject({
      value: 'FNAME',
      label: 'First Name',
      meta: 'FNAME',
    })
  })

  it('parses JSON objects while keeping expressions and partial JSON as raw text', () => {
    expect(parseMailchimpFieldsInput('')).toEqual({})
    expect(parseMailchimpFieldsInput('{"FNAME":"Ada"}')).toEqual({ FNAME: 'Ada' })
    expect(parseMailchimpFieldsInput('{{ $json.merge_fields }}')).toBe('{{ $json.merge_fields }}')
    expect(parseMailchimpFieldsInput('{"FNAME":')).toBe('{"FNAME":')
  })

  it('round-trips raw JSON formatting for object values', () => {
    expect(rawMailchimpFields({ FNAME: 'Ada' })).toBe('{\n  "FNAME": "Ada"\n}')
    expect(rawMailchimpFields('{{ $json.merge_fields }}')).toBe('{{ $json.merge_fields }}')
  })

  it('picks the next unused discovered field before falling back to custom_field_N', () => {
    expect(nextMailchimpFieldName({ FNAME: 'Ada' }, MAILCHIMP_FALLBACK_FIELDS)).toBe('LNAME')
    expect(nextMailchimpFieldName(
      Object.fromEntries(MAILCHIMP_FALLBACK_FIELDS.map((field) => [field.name, 'x'])),
      MAILCHIMP_FALLBACK_FIELDS,
    )).toBe('custom_field_1')
  })

  it('renames a mapped field without dropping its value and rejects duplicates', () => {
    const renamed = renameMailchimpField({ FNAME: 'Ada', LNAME: 'Lovelace' }, 'FNAME', 'FIRST_NAME')
    expect(renamed).toEqual({
      ok: true,
      record: { FIRST_NAME: 'Ada', LNAME: 'Lovelace' },
    })
    const duplicate = renameMailchimpField({ FNAME: 'Ada', LNAME: 'Lovelace' }, 'FNAME', 'LNAME')
    expect(duplicate.ok).toBe(false)
    expect(duplicate.error).toContain('already mapped')
  })

  it('builds field hints, placeholders, and structured ADDRESS updates', () => {
    const field = {
      name: 'COLOR',
      label: 'Color',
      type: 'radio',
      required: true,
      options: [{ label: 'Red', value: 'red' }],
      description: 'Pick one',
    }
    expect(mailchimpFieldHint(field)).toContain('Type: radio')
    expect(mailchimpFieldHint(field)).toContain('Allowed: red')
    expect(mailchimpFieldHint(field)).toContain('Pick one')
    expect(mailchimpFieldPlaceholder({ type: 'birthday' }, 'BIRTHDAY')).toContain('MM/DD')
    expect(isMailchimpAddressField({ type: 'address' })).toBe(true)
    expect(isMailchimpAddressField({ type: 'text' })).toBe(false)

    const next = setMailchimpAddressPart({ addr1: '1 Main St' }, 'city', 'London')
    expect(next).toEqual({ addr1: '1 Main St', city: 'London' })
    expect(setMailchimpAddressPart(next, 'city', '')).toEqual({ addr1: '1 Main St' })
    expect(normalizeMailchimpAddress({ city: 'London' })).toEqual({ city: 'London' })
    expect(MAILCHIMP_ADDRESS_PARTS.map((part) => part.key)).toEqual([
      'addr1',
      'addr2',
      'city',
      'state',
      'zip',
      'country',
    ])
  })
})
