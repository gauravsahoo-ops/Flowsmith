import { describe, expect, it } from 'vitest'
import { initVitals } from './vitals'

describe('initVitals', () => {
  it('is a safe no-op without an endpoint or browser', () => {
    expect(() => initVitals()).not.toThrow()
  })
})
