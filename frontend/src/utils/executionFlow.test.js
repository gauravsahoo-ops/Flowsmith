import { describe, expect, it } from 'vitest'

import { deriveEdgeState } from './executionFlow'

describe('deriveEdgeState', () => {
  it('activates data-flow animation only while data moves into a running node', () => {
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'running', running: true })).toBe('active')
  })

  it('never animates while a source is still processing or the run is not live', () => {
    expect(deriveEdgeState({ sourceStatus: 'running', targetStatus: 'running', running: true })).toBe('idle')
    expect(deriveEdgeState({ sourceStatus: 'running', targetStatus: null, running: true })).toBe('idle')
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'running', running: false })).toBe('idle')
  })

  it('maps completed, next, waiting, error and skipped edges as static states', () => {
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'success', running: false })).toBe('completed')
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'success', running: true })).toBe('completed')
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: null, running: true })).toBe('next')
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'waiting_approval', running: true })).toBe('waiting')
    expect(deriveEdgeState({ sourceStatus: 'failed', targetStatus: null, running: true })).toBe('error')
    expect(deriveEdgeState({ sourceStatus: 'success', targetStatus: 'skipped', running: true })).toBe('skipped')
  })
})
