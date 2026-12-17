import { describe, expect, it } from 'vitest'
import {
  HUBSPOT_FALLBACK_FIELDS,
  hubSpotFieldHint,
  hubSpotFieldOptions,
  hubSpotFieldControlKind,
  hubSpotDateInputValue,
  hubSpotDateTimeInputValue,
  hubSpotDateTimeOutputValue,
  normalizeHubSpotProperties,
  parseHubSpotPropertiesInput,
  rawHubSpotProperties,
  renameHubSpotProperty,
  nextHubSpotFieldName,
} from './hubspotFields'

describe('hubspotFields helpers', () => {
  it('normalizes only plain property maps', () => {
    const record = { email: 'a@b.com' }
    expect(normalizeHubSpotProperties(record)).toBe(record)
    expect(normalizeHubSpotProperties('{{ $json.properties }}')).toEqual({})
    expect(normalizeHubSpotProperties(['email'])).toEqual({})
    expect(normalizeHubSpotProperties(null)).toEqual({})
  })

  it('parses valid JSON objects but preserves expressions and partial JSON', () => {
    expect(parseHubSpotPropertiesInput('')).toEqual({})
    expect(parseHubSpotPropertiesInput('{"email":"a@b.com","age":5}')).toEqual({
      email: 'a@b.com',
      age: 5,
    })
    expect(parseHubSpotPropertiesInput('{{ $json.properties }}')).toBe('{{ $json.properties }}')
    expect(parseHubSpotPropertiesInput('{"email":')).toBe('{"email":')
    expect(parseHubSpotPropertiesInput('[1,2]')).toBe('[1,2]')
  })

  it('serializes object properties for the raw editor', () => {
    expect(rawHubSpotProperties({ email: 'a@b.com' })).toBe('{\n  "email": "a@b.com"\n}')
    expect(rawHubSpotProperties('{{ $json.properties }}')).toBe('{{ $json.properties }}')
    expect(rawHubSpotProperties(undefined)).toBe('')
  })

  it('builds searchable field options with labels and API names', () => {
    const options = hubSpotFieldOptions([
      { name: 'email', label: 'Email', type: 'string', required: true },
      { name: 'lifecyclestage', label: 'Lifecycle Stage', type: 'enumeration' },
      { name: 'bad' },
      null,
    ])
    expect(options[0]).toMatchObject({
      value: 'email',
      label: 'Email',
      meta: 'email',
    })
    expect(options[0].description).toContain('string')
    expect(options[0].description).toContain('required')
    expect(options[1]).toMatchObject({
      value: 'lifecyclestage',
      label: 'Lifecycle Stage',
      meta: 'lifecyclestage',
    })
    expect(options[2]).toMatchObject({ value: 'bad', label: 'bad' })
  })

  it('picks the next unused discovered property or a custom fallback name', () => {
    expect(nextHubSpotFieldName({}, [{ name: 'email' }, { name: 'firstname' }])).toBe('email')
    expect(nextHubSpotFieldName({ email: 'x' }, [{ name: 'email' }, { name: 'firstname' }])).toBe('firstname')
    expect(
      nextHubSpotFieldName(
        { custom_property_1: 'x', custom_property_2: 'y' },
        [{ name: 'eggs' }],
      ),
    ).toBe('eggs')
    expect(nextHubSpotFieldName({ custom_property_1: 'x' }, [])).toBe('custom_property_2')
  })

  it('renames properties in place and rejects duplicates', () => {
    const renamed = renameHubSpotProperty(
      { email: '{{ $json.email }}', firstname: 'Ada' },
      'email',
      'work_email',
    )
    expect(renamed.ok).toBe(true)
    expect(Object.keys(renamed.record)).toEqual(['work_email', 'firstname'])
    expect(renamed.record.work_email).toBe('{{ $json.email }}')

    const duplicate = renameHubSpotProperty({ email: '', firstname: 'Ada' }, 'email', 'firstname')
    expect(duplicate.ok).toBe(false)
    expect(duplicate.error).toContain('already mapped')
  })

  it('formats field type, options and description hints', () => {
    const hint = hubSpotFieldHint({
      type: 'enumeration',
      options: [
        { label: 'Lead', value: 'lead' },
        { label: 'Customer', value: 'customer' },
      ],
      description: 'Lifecycle stage of the contact',
    })
    expect(hint).toContain('Type: enumeration')
    expect(hint).toContain('Allowed: lead, customer')
    expect(hint).toContain('Lifecycle stage of the contact')
  })

  it('provides labelled fallback fields when discovery is unavailable', () => {
    expect(HUBSPOT_FALLBACK_FIELDS.contacts.length).toBeGreaterThan(0)
    expect(HUBSPOT_FALLBACK_FIELDS.companies.some((field) => field.name === 'name')).toBe(true)
    expect(HUBSPOT_FALLBACK_FIELDS.deals.some((field) => field.name === 'dealstage')).toBe(true)
    expect(HUBSPOT_FALLBACK_FIELDS.tickets.some((field) => field.name === 'subject')).toBe(true)
  })

  it('chooses typed controls from property metadata', () => {
    expect(hubSpotFieldControlKind({ type: 'number' })).toBe('number')
    expect(hubSpotFieldControlKind({ type: 'date' })).toBe('date')
    expect(hubSpotFieldControlKind({ type: 'datetime' })).toBe('datetime')
    expect(hubSpotFieldControlKind({ type: 'bool', options: [{ value: 'true' }, { value: 'false' }] })).toBe('boolean')
    expect(hubSpotFieldControlKind({ type: 'enumeration', options: [{ label: 'A', value: 'A' }] })).toBe('select')
    expect(hubSpotFieldControlKind({ type: 'enumeration', options: [] })).toBe('text')
    expect(hubSpotFieldControlKind({ type: 'string' })).toBe('text')
    expect(hubSpotFieldControlKind({ type: 'object_coordinates' })).toBe('text')
  })

  it('converts date and datetime values for typed controls', () => {
    expect(hubSpotDateInputValue('2026-12-31')).toBe('2026-12-31')
    expect(hubSpotDateInputValue('2026-12-31T12:30:00.000Z')).toBe('2026-12-31')
    expect(hubSpotDateInputValue('')).toBe('')
    const iso = '2026-12-31T12:30:00.000Z'
    const local = hubSpotDateTimeInputValue(iso)
    expect(local).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/)
    expect(hubSpotDateTimeOutputValue(local)).toBe(iso)
    expect(hubSpotDateTimeOutputValue('')).toBe('')
  })
})
