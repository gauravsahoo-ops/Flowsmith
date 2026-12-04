import { describe, expect, it } from 'vitest'
import { virtualRange } from './virtualRange'

describe('virtualRange', () => {
  it('renders only the visible window plus overscan', () => {
    const range = virtualRange({
      scrollTop: 600,
      viewportHeight: 300,
      rowHeight: 60,
      count: 583,
      overscan: 2,
    })
    expect(range.start).toBe(8)
    expect(range.end).toBe(17)
    expect(range.visibleCount).toBe(9)
    expect(range.topPad).toBe(480)
  })

  it('clamps at the start and end', () => {
    expect(virtualRange({ scrollTop: 0, viewportHeight: 300, rowHeight: 60, count: 583 }))
      .toMatchObject({ start: 0, topPad: 0 })
    const end = virtualRange({
      scrollTop: 60000,
      viewportHeight: 300,
      rowHeight: 60,
      count: 583,
    })
    expect(end.end).toBe(583)
    expect(end.bottomPad).toBe(0)
  })

  it('handles empty lists without negative padding', () => {
    const range = virtualRange({ scrollTop: 0, viewportHeight: 300, rowHeight: 60, count: 0 })
    expect(range.start).toBe(0)
    expect(range.end).toBe(0)
    expect(range.visibleCount).toBe(0)
    expect(range.topPad).toBe(0)
    expect(range.bottomPad).toBe(0)
  })
})
