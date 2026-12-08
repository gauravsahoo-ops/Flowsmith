import { describe, expect, it } from 'vitest'

import { isNextNode } from './executionNext'

const edges = [
  { source: 'a', target: 'b' },
  { source: 'c', target: 'b' },
]

describe('isNextNode', () => {
  it('marks a node next when all parents finished', () => {
    expect(isNextNode({
      id: 'b',
      status: undefined,
      edges,
      nodeStatuses: { a: 'success', c: 'success' },
      running: true,
    })).toBe(true)
  })

  it('does not mark a node next while a parent is still running', () => {
    expect(isNextNode({
      id: 'b',
      status: undefined,
      edges,
      nodeStatuses: { a: 'success', c: 'running' },
      running: true,
    })).toBe(false)
  })

  it('does not mark started, root, or idle-run nodes next', () => {
    expect(isNextNode({
      id: 'b', status: 'success', edges, nodeStatuses: { a: 'success', c: 'success' }, running: true,
    })).toBe(false)
    expect(isNextNode({
      id: 'root', status: undefined, edges, nodeStatuses: {}, running: true,
    })).toBe(false)
    expect(isNextNode({
      id: 'b', status: undefined, edges, nodeStatuses: { a: 'success', c: 'success' }, running: false,
    })).toBe(false)
  })
})
