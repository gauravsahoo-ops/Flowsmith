import { describe, expect, it } from 'vitest'
import {
  columnKeyToNumber,
  columnNumberToLetter,
  nextSheetColumnNumber,
  normalizeSheetColumns,
  parseRangeColumns,
  sheetColumnDisplayLabel,
  sortedSheetColumns,
} from './googleSheetsColumns'

describe('googleSheetsColumns helpers', () => {
  it('converts column numbers to letters and back', () => {
    expect(columnNumberToLetter(1)).toBe('A')
    expect(columnNumberToLetter(19)).toBe('S')
    expect(columnNumberToLetter(26)).toBe('Z')
    expect(columnNumberToLetter(27)).toBe('AA')
    expect(columnKeyToNumber('A')).toBe(1)
    expect(columnKeyToNumber('s')).toBe(19)
    expect(columnKeyToNumber(27)).toBe(27)
    expect(columnKeyToNumber('0')).toBeNull()
  })

  it('parses column ranges from A1 notation', () => {
    expect(parseRangeColumns('Sheet1!A2:S1000')).toEqual({ start: 1, end: 19 })
    expect(parseRangeColumns("'Data 2026'!C5:F20")).toEqual({ start: 3, end: 6 })
    expect(parseRangeColumns('Sheet1')).toBeNull()
  })

  it('normalizes column maps and legacy value arrays', () => {
    expect(normalizeSheetColumns({ A: 'one', '3': 'three' })).toEqual({
      '1': 'one',
      '3': 'three',
    })
    expect(normalizeSheetColumns({}, ['{{ $json.a }}', '{{ $json.b }}'])).toEqual({
      '1': '{{ $json.a }}',
      '2': '{{ $json.b }}',
    })
    expect(normalizeSheetColumns({ '2': 'kept' }, ['legacy'])).toEqual({
      '2': 'kept',
    })
  })

  it('sorts cards by spreadsheet column and picks the next column', () => {
    expect(sortedSheetColumns({ '5': 'E', '2': 'B' }).map((entry) => entry.column)).toEqual([2, 5])
    expect(nextSheetColumnNumber({ '1': 'A', '4': 'D' })).toBe(5)
    expect(nextSheetColumnNumber({})).toBe(1)
    expect(sheetColumnDisplayLabel(1)).toBe('Column 1 (A)')
  })
})
