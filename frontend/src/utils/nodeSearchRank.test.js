import { describe, expect, it } from 'vitest'

import { rankNodeSearch } from './nodeSearchRank'

const nodes = [
  { type: 'split_out', display_name: 'Split Out' },
  { type: 'salesforce', display_name: 'Salesforce' },
  { type: 'salesforce_legacy', display_name: 'Salesforce (Legacy)' },
]
const searchText = new Map([
  ['split_out', 'split out turn a list inside items into separate items'],
  ['salesforce', 'salesforce crm accounts contacts leads opportunities'],
  ['salesforce_legacy', 'legacy salesforce crm connector'],
])

describe('rankNodeSearch', () => {
  it('puts direct name matches first for "sales"', () => {
    const ranked = rankNodeSearch('sales', nodes, searchText)
    expect(ranked[0].type).toBe('salesforce')
    expect(ranked.map((n) => n.type)).toContain('split_out')
  })

  it('prefers prefix over substring on equal fuzzy matches', () => {
    const ranked = rankNodeSearch('sales', [
      { type: 'a', display_name: 'Enterprise Sales' },
      { type: 'b', display_name: 'Salesforce' },
    ], new Map([
      ['a', 'enterprise sales'],
      ['b', 'salesforce'],
    ]))
    expect(ranked[0].type).toBe('b')
  })
})
